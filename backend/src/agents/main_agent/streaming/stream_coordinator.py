"""
Stream coordinator for managing agent streaming lifecycle
"""

import asyncio
import threading
import contextvars
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple, Union

from agents.main_agent.config.constants import EnvVars
from agents.main_agent.session.hooks.prefix_fingerprint import (
    get_prefix_fingerprint,
    reset_prefix_fingerprints,
)
from agents.main_agent.session.hooks.context_attribution import (
    get_context_breakdown,
    get_prefix_token_split,
)
from apis.shared.observability.prefix_tokens import prompt_tokens_from_usage
from apis.shared.conversation_archive.live import appended_since, tail_anchor
from apis.shared.feature_flags import (
    cost_diagnostics_enabled,
    history_count_prefetch_enabled,
)
from apis.shared.errors import (
    ConversationalErrorEvent,
    ErrorCode,
    StreamErrorEvent,
    build_conversational_error_event,
    model_read_timeout_phase,
    provider_unavailable_message,
)
from apis.shared.observability.emf import emit_model_read_timeout
from apis.shared.sessions.ledger_rollups import TURN_OUTCOMES
from agents.main_agent.session.hooks.declined_answer import DECLINED_NOTICE
from agents.main_agent.session.hooks.declined_answer import needs_notice as needs_declined_notice
from agents.main_agent.session.hooks.tool_loop_guard import ToolLoopStop

from .history_count import HistoryCount, count_created_before
from .stream_processor import process_agent_stream

# Processed event types that mean the model has started answering: text, a
# tool call's first block or input, or reasoning. The first one of a turn
# closes the first-token clock (`turn_first_token`, docs/specs/turn-path-ttft.md
# P1b) — a tool-first turn's "first token" is its tool call, which is what the
# user sees appear.
_FIRST_MODEL_OUTPUT_TYPES = frozenset(
    {"content_block_start", "content_block_delta", "reasoning", "tool_use"}
)

#: How a turn ended, recorded as ``outcome`` on each of its ``C#`` cost rows
#: (release-ledger spec §5.1). ``completed``: the success path; ``paused``:
#: the success path, stopped on an interrupt waiting for the user; ``error``:
#: a failure arm (an agent error, a coordinator exception, a max_tokens
#: truncation); ``stopped``: the cooperative Stop arm; ``interrupted``: torn
#: down by the connection closing. ``TURN_OUTCOMES`` is declared in
#: ``apis.shared.sessions.ledger_rollups``, beside the ledger writer that counts
#: them, because app-api runs that writer too and may not import ``agents``.


def _turn_clock_call(turn_clock: Any, method: str, *args: Any) -> None:
    """Call a method on the turn's clock if one was passed. Never raises.

    Duck-typed: the clock is inference-api's ``TurnPrelude``, which this
    package must not import (``tests/architecture/test_import_boundaries.py``).
    """
    if turn_clock is None:
        return
    try:
        getattr(turn_clock, method)(*args)
    except Exception:  # noqa: BLE001 - a measurement must not break a turn
        logger.debug("Turn clock %s skipped", method, exc_info=True)

logger = logging.getLogger(__name__)

# How long the status merge waits on the agent stream before looking at the
# hook again. Small enough that "Running list_assignments" lands while that
# tool is actually running; large enough that a silent stretch costs a handful
# of wakeups a second and nothing else.
_STATUS_POLL_SECONDS = 0.1


class _StatusFrame:
    """A ready-to-emit ``agent_status`` SSE travelling with the agent's events.

    The merge yields these alongside the processed agent events so the
    coordinator keeps ONE loop over ONE stream. A class rather than a tagged
    dict because the loop body reads `event.get("type")` on everything else —
    a dict would have to be excluded by a value check, and a frame whose text
    happened to look like an event type would be a very unpleasant bug.
    """

    __slots__ = ("sse",)

    def __init__(self, sse: str) -> None:
        self.sse = sse


class _CooperativeStopSignal(Exception):
    """Internal: a user Stop was observed mid-stream (cooperative cancellation).

    Raised from the stream loop when ``session_manager.cancelled`` is set, and
    caught in ``stream_response`` to persist the partial + end the stream
    cleanly. A plain ``Exception`` (not ``CancelledError``) so it never reaches
    the ASGI server as a spurious task cancellation when the client is still
    connected, and so the generic ``except Exception`` error arm can't mistake
    a deliberate stop for a failure.
    """


def _memory_extraction_of(main_agent_wrapper: Any) -> bool:
    """Whether the turn's own session manager extracts long-term memory.

    A synthetic write (an error reply, an interrupted partial) goes through a
    fresh manager, which must inherit the turn's extraction setting:
    an Agent conversation's partial answer is knowledge-base material like the
    rest, and a read-only turn learns nothing.
    """
    manager = getattr(main_agent_wrapper, "session_manager", None)
    return getattr(manager, "memory_extraction", True) is not False


def _disclosed_skill_names(main_agent_wrapper: Any) -> Optional[Tuple[str, ...]]:
    """The skill names the turn's agent can activate, or ``None`` when it cannot say.

    Read from the agent's configuration (``ChatAgent.disclosed_skill_names``),
    after the turn, for a compaction cut to name only skills that are still
    available. ``None`` for an agent that does not expose it; anything other
    than a tuple of strings is treated the same way.
    """
    value = getattr(main_agent_wrapper, "disclosed_skill_names", None)
    if not isinstance(value, tuple) or not all(isinstance(n, str) for n in value):
        return None
    return value


def _model_provider_value(model_config: Any) -> Optional[str]:
    """The ``ModelProvider`` value the turn's model runs on, or ``None`` if unknown.

    ``get_provider`` is the detection ``AgentFactory`` builds the model from,
    so a continuation is judged by the transport it is actually sent over.
    """
    get_provider = getattr(model_config, "get_provider", None)
    if not callable(get_provider):
        return None
    try:
        provider = get_provider()
    except Exception:  # noqa: BLE001 — an unreadable config keeps the model-id rule alone
        logger.debug("Could not resolve the model provider for a continuation", exc_info=True)
        return None
    return getattr(provider, "value", provider) or None


# How long a failed turn may wait for the model's display name. The catalog
# read is usually a cache hit; this only stops a slow one from holding the
# error reply back. Never on the success path.
_OUTAGE_MODEL_NAME_TIMEOUT_SECONDS = 2.0


async def _outage_model_name(model_id: Optional[str]) -> Optional[str]:
    """The catalog's display name for a model, or ``None`` if it can't be read in time."""
    if not model_id:
        return None
    try:
        from apis.shared.costs.pricing_config import get_model_by_model_id

        record = await asyncio.wait_for(
            get_model_by_model_id(model_id), timeout=_OUTAGE_MODEL_NAME_TIMEOUT_SECONDS
        )
    except Exception:  # noqa: BLE001 — the reply still goes out, unnamed
        logger.debug("Could not read the display name for %s", model_id, exc_info=True)
        return None
    name = getattr(record, "model_name", None)
    return name if isinstance(name, str) and name.strip() else None


async def _describe_provider_outage(
    event: ConversationalErrorEvent, main_agent_wrapper: Any
) -> ConversationalErrorEvent:
    """Name the turn's model and provider in a provider-outage reply.

    The classifiers that recognize the outage (the force-stop formatter, and
    ``build_conversational_error_event`` for a raised error) know only the
    error text. The coordinator knows the model, so it rebuilds the copy here
    and puts the model on ``metadata``, where the SPA reads it for the
    outage label and "Try again". Ids and display names only.
    """
    model_config = getattr(main_agent_wrapper, "model_config", None)
    model_id = getattr(model_config, "model_id", None)
    provider = _model_provider_value(model_config)
    model_name = await _outage_model_name(model_id)

    metadata: Dict[str, Any] = dict(event.metadata or {})
    metadata["error_kind"] = "provider_unavailable"
    if model_id:
        metadata["model_id"] = model_id
    if model_name:
        metadata["model_name"] = model_name
    if provider:
        metadata["provider"] = provider
    return event.model_copy(
        update={
            "message": provider_unavailable_message(model_name, provider),
            "metadata": metadata,
        }
    )


def _record_model_read_timeout(
    error_text: str, main_agent_wrapper: Any, session_id: Optional[str]
) -> None:
    """Count a turn a model read timeout ended (``ModelReadTimeout``, alarmed).

    Called from the in-loop ``error`` arm, where both a force-stop and an
    exception raised inside the agent stream arrive. Nothing else records it:
    the turn reports no usage, so it writes no ``C#`` row.
    """
    phase = model_read_timeout_phase(error_text.lower())
    if phase is None:
        return
    model_config = getattr(main_agent_wrapper, "model_config", None)
    retry_config = getattr(model_config, "retry_config", None)
    emit_model_read_timeout(
        model_id=getattr(model_config, "model_id", None),
        phase=phase,
        read_timeout_seconds=getattr(retry_config, "read_timeout", None),
        session_id=session_id,
    )


def reset_cancellation_state(agent: Any, session_manager: Any) -> None:
    """Clear a cancel flag armed by a PREVIOUS turn on this agent.

    ``session_manager.cancelled`` lives on the ``TurnBasedSessionManager`` the
    agent cache reuses across turns (#741/#751). It is set by
    ``_mark_session_cancelled`` and never reset there, and the lease heartbeat
    can observe a cancel just as a turn finishes, which sets the flag with no
    turn left to consume it.

    Left sticky, it silently breaks every later turn in the session:
    ``StopHook`` cancels each tool at its boundary, ``append_message`` drops
    each message, and the in-loop check below raises ``_CooperativeStopSignal``
    on the first event. Reset at the head of the turn, the same per-turn
    discipline ``reset_prefix_fingerprints`` follows, and for the same reason.

    Strands' own signal needs no reset. The turn's cancellation reaches
    Strands as a per-turn ``cancel_signal`` passed to ``stream_async``, never
    as ``agent.cancel()``, so Strands' internal event is set only while an
    invocation is running and is cleared by ``stream_async``'s own ``finally``.
    ``agent`` is kept in the signature for callers and for symmetry.
    """
    if session_manager is not None and getattr(session_manager, "cancelled", False):
        logger.info("Clearing a stale cancel flag left by a previous turn")
        session_manager.cancelled = False
    # Messages a late cancel refused with no stop arm left to take them back
    # out describe a turn that is over; never let this turn act on them.
    take_refused = getattr(session_manager, "take_unpersisted_while_cancelled", None)
    if callable(take_refused):
        take_refused()


def _is_interrupt_resume_prompt(prompt: Any) -> bool:
    """True when `prompt` is Strands' resume payload for a paused turn.

    Mirrors ``strands.interrupt.InterruptState.resume``'s own acceptance test
    — a list whose every content block carries nothing but ``interruptResponse``
    — so we can never disagree with it about what counts as a resume.

    One deliberate difference: an EMPTY list is not a resume here. Strands
    tolerates it (``all()`` over nothing is True), but in this codebase ``[]``
    is the max_tokens "Continue" prompt (``chat_agent.py``), and ``if
    interrupt_responses:`` means a real resume always carries at least one
    entry. Treating ``[]`` as a resume would leave a stale pause armed on a
    continuation.
    """
    if not isinstance(prompt, list) or not prompt:
        return False
    return all(
        isinstance(content, dict)
        and content
        and all(key == "interruptResponse" for key in content)
        for content in prompt
    )


def _message_has_tool_use(message: Any) -> bool:
    if not isinstance(message, dict):
        return False
    return any(
        isinstance(block, dict) and "toolUse" in block
        for block in (message.get("content") or [])
    )


def _drop_abandoned_turn_tail(messages: List[Dict[str, Any]]) -> int:
    """Pop trailing messages until history ends on a completed assistant turn.

    Mutates in place and returns the number dropped. In-place is mandatory:
    the message list is **aliased** across the cached agents serving one
    session (#741/#750, see ``_adopt_session_conversation``), and rebinding
    mid-life silently breaks that alias.
    """
    dropped = 0
    while messages:
        last = messages[-1]
        if (
            isinstance(last, dict)
            and last.get("role") == "assistant"
            and not _message_has_tool_use(last)
        ):
            break
        messages.pop()
        dropped += 1
    return dropped


def reset_stale_interrupt_state(agent: Any, prompt: Any) -> None:
    """Abandon a pause left by a PREVIOUS turn when this turn isn't a resume.

    When ``OAuthConsentHook`` (or the tool-approval hook) calls
    ``event.interrupt(...)``, Strands sets ``_interrupt_state.activated`` and
    stops. If the user never completes consent and instead just types a new
    message, that flag is still set on the cached agent — and
    ``InterruptState.resume`` rejects a plain string prompt with
    ``TypeError: prompt_type=<class 'str'> | must resume from interrupt with
    list of interruptResponse's``. It reached the user as a non-recoverable
    ``stream_error``: the session was stuck, because every subsequent fresh
    turn hit the same flag.

    The "a fresh turn supersedes a paused turn" policy already exists — see
    ``clear_paused_turn`` / ``clear_interrupted_turn`` in
    ``inference_api/chat/routes.py``. Those only clear the DynamoDB side; the
    live object on the cached agent was missed. Same sticky-state-on-a-cached-
    agent family as the cancel flags above.

    Deactivating is not enough on its own. Strands appends the assistant
    ``toolUse`` message to ``agent.messages`` *before* running tools
    (``event_loop.py``), and on interrupt it returns without ever appending
    the matching ``toolResult`` — so history ends on an unanswered tool call.
    ``_repair_tool_pairing`` can't help here: it deliberately leaves a
    *trailing* toolUse alone ("left for prompt-arrival handling") and doesn't
    even count it as a violation, so at this point in the turn it no-ops. Left
    as-is, Strands appends the new user message behind the dangling toolUse
    and Bedrock rejects the request.

    So we drop the abandoned turn back to the last completed assistant turn.
    That clears the unanswered toolUse *and* leaves the history ending on an
    assistant message, so the incoming user prompt keeps roles alternating.
    Synthesizing an error ``toolResult`` instead would satisfy the pairing
    rule but leave two consecutive user turns (the synthetic result, then the
    real prompt), which Bedrock rejects just the same.

    Dropping messages rewrites the prompt-cache prefix, so this costs a cache
    write — on a turn the user has already abandoned, which is the right place
    to spend it. Nothing is lost from the *conversation*: the abandoned turn
    produced no assistant answer, and the transcript the user sees is
    persisted separately.
    """
    interrupt_state = getattr(agent, "_interrupt_state", None)
    if interrupt_state is None or not getattr(interrupt_state, "activated", False):
        return

    if _is_interrupt_resume_prompt(prompt):
        return

    logger.info(
        "Abandoning a paused turn: this turn is not an interrupt resume "
        "(%d pending interrupt(s))",
        len(getattr(interrupt_state, "interrupts", None) or {}),
    )

    try:
        interrupt_state.deactivate()
    except Exception:
        logger.exception("Failed to deactivate stale interrupt state")
        return

    messages = getattr(agent, "messages", None)
    if not isinstance(messages, list) or not messages:
        return

    dropped = _drop_abandoned_turn_tail(messages)
    if dropped:
        logger.info(
            "Dropped %d message(s) from the abandoned turn so the incoming "
            "prompt lands on a valid history",
            dropped,
        )


def _mark_audited(event: Dict[str, Any], invocation_state: Dict[str, Any]) -> None:
    """Add ``audited`` and ``source`` to an unattended call's ``tool_result`` event data, in place. No I/O.

    ``source`` is the catalog tool id behind the call, which the scheduled-runs worker checks a
    run's open-loop updates against (personal-assistants.md §6.4).
    """
    from agents.main_agent.core.action_audit import audited_class, call_source

    data = event.get("data")
    if not isinstance(data, dict):
        return
    result = data.get("tool_result")
    tool_use_id = result.get("toolUseId") if isinstance(result, dict) else None
    call_class = audited_class(invocation_state, str(tool_use_id or ""))
    if call_class:
        data["audited"] = call_class
    source = call_source(invocation_state, str(tool_use_id or ""))
    if source:
        data["source"] = source


class StreamCoordinator:
    """Coordinates streaming lifecycle for agent responses"""

    def __init__(self):
        """
        Initialize stream coordinator

        The new implementation is stateless and uses pure functions,
        so no dependencies are needed in the constructor.
        """
        pass

    async def stream_response(
        self,
        agent: Any,
        prompt: Union[str, List[Dict[str, Any]]],
        session_manager: Any,
        session_id: str,
        user_id: str,
        main_agent_wrapper: Any = None,
        citations: Optional[List] = None,
        original_message: Optional[str] = None,
        turn_agent_id: Optional[str] = None,
        turn_project_id: Optional[str] = None,
        turn_attachment_plan: Optional[Dict[str, Any]] = None,
        turn_pasted_chars: Optional[int] = None,
        turn_lease: Any = None,
        turn_started_at: Optional[float] = None,
        poll_side_frame: Optional[Callable[[], Optional[str]]] = None,
        turn_clock: Any = None,
        invocation_state: Optional[Dict[str, Any]] = None,
        cancel_signal: Optional[threading.Event] = None,
        turn_tool_summaries: bool = True,
    ) -> AsyncGenerator[str, None]:
        """
        Stream agent responses with proper lifecycle management

        This method now also collects metadata during streaming and stores it
        after the stream completes.

        Args:
            agent: Strands Agent instance (internal agent)
            prompt: User prompt (string or ContentBlock list)
            session_manager: Session manager for persistence
            session_id: Session identifier
            user_id: User identifier
            main_agent_wrapper: MainAgent wrapper instance (has model_config, enabled_tools, etc.)
            citations: Optional list of citation dicts from RAG retrieval to persist with metadata
            original_message: Original user message before RAG augmentation (for clean UI display)
            turn_agent_id: Which Agent ran this turn (#756), recorded on each cost row so a
                deliberate `@`-mention prefix swap is distinguishable from the
                nondeterministic-ordering regression the fingerprints exist to catch.
                Passed per turn rather than read off the agent: the agent instance is cached
                and shared across turns, so per-turn state must never live on it (#741/#751).
            turn_project_id: The Shared Project whose harness ran this turn (None for any
                other turn). Recorded on each cost row as ``projectId``; the metadata writer
                also adds the call to the project's monthly ``COST#`` rollup.
            turn_attachment_plan: The turn's ``AttachmentPlan.to_row()`` (per file: mode,
                class, tokens, reason, upload id; ``docs/specs/unified-attachment-delivery.md``
                §8.2), or None for a turn with no attachments. Written as ``attachmentPlan``
                on the turn's last cost row, after the stream. Per turn, like turn_agent_id.
            turn_pasted_chars: Characters of the user's message the composer counted as
                pasted, or None. Written as ``pastedChars`` on the turn's last cost row,
                beside ``attachmentPlan``; never reaches the prompt.
            turn_lease: This turn's single-flight ``SessionLease``, which doubles as the
                mid-turn steering inbox. Stamped onto the session manager for the life of
                the turn so ``SteeringHook`` can read it at each tool boundary — and
                stamped *unconditionally*, including to None, for the same reason
                ``reset_cancellation_state`` exists: a lease left behind by a previous
                turn on a cached agent would be read against a row that no longer names us.
            poll_side_frame: Non-blocking check for one formatted SSE frame produced
                outside the agent stream (the first turn's ``session_title``). Polled
                on every pass of the live status merge, so the frame goes out within
                one poll interval of being ready instead of waiting for the agent
                stream's next event. Must be idempotent: the caller keeps checking it
                between events too.
            turn_clock: The turn's ``TurnPrelude`` (duck-typed), continued here
                past the agent build: ``head_of_turn.*`` sub-stages, then
                ``pre_model`` (closed at the status hook's first
                ``BeforeModelCallEvent`` stamp) and ``model`` at the first model
                output, then ``emit_first_token`` once that output has been
                yielded. Per turn, like ``turn_lease``; None disables it.
            invocation_state: Per-request client data for tools (the sign-in
                panel's frame height), passed to Strands as its
                ``invocation_state``. Strands gives it to tools and hooks and
                never to the model, so it cannot touch the cacheable prefix.
            cancel_signal: This turn's caller-owned cancellation event, passed
                to Strands as ``stream_async(cancel_signal=...)``. Strands
                mirrors it onto its internal signal for this invocation only,
                which reaches an in-flight MCP call and the tools queued behind
                it. Set together with ``session_manager.cancelled`` (flag
                first), so the in-loop check below still owns the stop.
            turn_tool_summaries: False on a quiet-watcher run, whose
                conversation is usually deleted unread, so no Nova Micro
                tool-batch summary is made for it. Per turn, like
                ``turn_agent_id``, because the agent is cached.

        Yields:
            str: SSE formatted events
        """
        # Everything since the agent was ready: the route's generator wiring,
        # the `prepared` frame, quota warnings and the prompt build.
        _turn_clock_call(turn_clock, "mark", "head_of_turn.handoff")

        # Set environment variables for browser session isolation
        os.environ[EnvVars.SESSION_ID] = session_id
        os.environ[EnvVars.USER_ID] = user_id

        # Per-turn prompt-cache prefix fingerprints: clear the previous
        # turn's entries so entry N of this turn maps to the turn's Nth
        # model call (the agent instance is cached across turns).
        reset_prefix_fingerprints(agent)

        # Same per-turn discipline: a cancel armed by a previous turn must not
        # brick this one. See ``reset_cancellation_state``.
        reset_cancellation_state(agent, session_manager)

        # This turn's steering inbox handle. Set unconditionally (None included)
        # so a lease from a previous turn on the cached agent can never be read
        # against a row a later turn now owns.
        if session_manager is not None:
            session_manager.turn_lease = turn_lease

        # Rewind (rewind spec §4.3): a rewind app-api recorded since the last
        # turn cuts the live list in place, before anything else reads it, so
        # the retained prefix stays byte-identical and is read from the prompt
        # cache. Its row read is reused by the compaction re-read just below.
        # Best-effort: never blocks the turn.
        if session_manager is not None and hasattr(session_manager, "apply_rewind"):
            try:
                session_manager.apply_rewind(agent)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"apply_rewind failed, continuing: {e}")

        # Paid-when-free compaction (spec §3.5): if a cut is parked, apply it
        # to the live list now — before the first model call — only when the
        # prefix re-write is free (cache expired, model/agent switched) or
        # unavoidable (hard ceiling). Runs on cached and freshly restored
        # agents alike; the session manager decides, this just supplies the
        # model|agent key. Best-effort: never blocks the turn.
        if session_manager is not None and hasattr(session_manager, "apply_pending_compaction"):
            try:
                _model_config = getattr(main_agent_wrapper, "model_config", None)
                _model_for_key = getattr(_model_config, "model_id", None)
                # The model's provider picks its cache window (an OpenAI
                # Responses entry outlives Bedrock's 5 minutes); read off the
                # config the agent was built from, no I/O.
                session_manager.apply_pending_compaction(
                    agent,
                    prefix_key=f"{_model_for_key}|{turn_agent_id or 'default'}",
                    model_id=_model_for_key,
                    model_provider=_model_provider_value(_model_config),
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"apply_pending_compaction failed, continuing: {e}")

        # Document offload (offload spec §4C, PR-4): in the same head-of-turn
        # slot, swap unpinned large documents for their digests and stub aged
        # document_read slices — only when the re-write is free or
        # unavoidable, decided by the session manager on the same cache-gap
        # facts. The incoming prompt is passed so a document the user just
        # named stays pinned. Best-effort: never blocks the turn.
        if session_manager is not None and hasattr(session_manager, "apply_document_offload"):
            try:
                session_manager.apply_document_offload(
                    agent,
                    prompt=prompt,
                    model_id=getattr(getattr(main_agent_wrapper, "model_config", None), "model_id", None),
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"apply_document_offload failed, continuing: {e}")

        # Likewise a pause armed by a previous turn: if the user abandoned an
        # OAuth/tool-approval consent and just typed again, the still-armed
        # interrupt state makes Strands reject this turn's prompt outright.
        # See ``reset_stale_interrupt_state``.
        reset_stale_interrupt_state(agent, prompt)

        # A "Continue" (empty-list prompt) on a model that does not continue
        # from assistant prefill would end the request on the partial assistant
        # message: Claude 4.6+ rejects it on every retry, and a Responses-API
        # model (GPT) starts the answer over. Send a fixed user turn instead.
        # Runs after everything above has settled the live list, and only reads
        # it: the history before the partial is unchanged.
        if isinstance(prompt, list) and not prompt:
            from apis.shared.models.assistant_prefill import continuation_prompt

            _continuation_config = getattr(main_agent_wrapper, "model_config", None)
            _continuation_model = getattr(_continuation_config, "model_id", None)
            _continuation_provider = _model_provider_value(_continuation_config)
            _continued = continuation_prompt(
                prompt, getattr(agent, "messages", None) or [], _continuation_model, _continuation_provider
            )
            if _continued is not prompt:
                logger.info(
                    "Continuation on %s (%s): history ends on assistant text and the model does not continue "
                    "from prefill; sending a continue turn instead",
                    _continuation_model,
                    _continuation_provider or "bedrock",
                )
                prompt = _continued
        # Compaction state re-read (#751), document offload, the resets above.
        _turn_clock_call(turn_clock, "mark", "head_of_turn.compaction")

        # Track timing for latency metrics
        stream_start_time = time.time()
        # Wall-clock turn start as a tz-aware datetime. Used post-turn to
        # tell which artifacts (HEAD.updated_at) were touched *this* turn
        # vs. carried over from earlier turns in the same session.
        turn_start_dt = datetime.now(timezone.utc)
        first_token_time: Optional[float] = None

        # Set when a create_artifact / update_artifact tool call is seen
        # this turn — the only turns that need the post-turn artifacts
        # query + `artifact` SSE emit. Normal turns pay nothing.
        artifact_tool_invoked = False
        # This turn's long-context opt-in, read once after its last model call:
        # the window the meter shows and the one the cut uses must agree.
        long_context_turn: Any = None

        # MCP Apps (PR #3): toolUseId -> tool name, learned from tool_use /
        # content_block_start events so a later tool_result can be matched
        # back to its catalog `_meta.ui`. `ui_resource_emitted` dedupes the
        # `ui_resource` SSE per toolUseId (a tool result can surface twice —
        # once via the lifecycle path, once via the tool path). Both stay
        # empty and unused unless AGENTCORE_MCP_APPS_HOST_ENABLED=true.
        ui_tool_use_names: Dict[str, str] = {}
        ui_resource_emitted: set[str] = set()
        # Dedupes the instant header-only `ui_resource` shell (empty html, no
        # `resources/read`) emitted at `content_block_start` so the App frame's
        # header replaces the tool rail immediately — separate from
        # `ui_resource_emitted` so it never blocks the full html-bearing emit.
        ui_header_emitted: set[str] = set()
        # MCP Apps (streaming tool input, SEP-1865): a UI tool's frame is
        # mounted early at its `content_block_start` so the App's bridge is
        # live *while* the model streams the tool's arguments. We map a
        # tool-use block's index -> toolUseId (deltas carry only the index)
        # and accumulate the raw `toolUse.input` fragments per toolUseId, then
        # emit healed `ui_tool_input_partial` SSEs so a progressively-rendering
        # App (e.g. Excalidraw's guided camera tour) animates as args arrive.
        ui_block_index_to_tool_use_id: Dict[int, str] = {}
        ui_partial_input_acc: Dict[str, str] = {}

        # Tool-batch summary tasks in flight for this turn. Each is a Nova
        # Micro side-channel call started when a tool batch closed; the emit
        # loop harvests whichever have finished, and `_collect_tool_summary_
        # events` rewrites this list in place as it drains. Per-turn only —
        # never state that outlives the turn, so the CLAUDE.md rule about
        # caching session state on an agent instance does not bite here.
        tool_summary_tasks: List[Any] = []

        # Accumulate metadata from stream
        accumulated_metadata: Dict[str, Any] = {"usage": {}, "metrics": {}}

        # Track individual metadata per assistant message during streaming
        # Each entry contains: usage, metrics, timing info (start_time, first_token_time, end_time)
        # This enables accurate per-message latency tracking for multi-turn tool use scenarios
        per_message_metadata: List[Dict[str, Any]] = []
        current_assistant_message_index = -1  # Track which assistant message we're on (0-indexed within this stream)
        # Model-call retries this turn (one `model_retry` event each); see the
        # `model_retry` branch in the loop.
        model_retries_seen = 0

        # Set once some path has taken ownership of writing this turn's cost
        # rows (the success block, a failure arm via
        # `_record_failed_turn_usage`, or an interruption arm via
        # `_persist_interruption`), so a later arm never meters the same
        # calls a second time.
        turn_usage_recorded = False

        # Accumulate the IN-FLIGHT assistant message's TEXT so an interruption
        # (client Stop / refresh / dropped socket) can persist the partial the
        # user already saw. Unlike max_tokens truncation — where Strands
        # recovers and appends the partial itself — a raw cancellation aborts
        # the turn before Strands commits the current message, so we
        # reconstruct it from the deltas here. Scope is strictly the message
        # currently streaming: TurnBasedSessionManager persists each COMPLETED
        # message immediately via the append_message hook (flush is a no-op),
        # so the accumulator resets at assistant `message_start` and clears at
        # `message_stop` — otherwise re-persisting it would duplicate text
        # from mid-turn messages that already landed in AgentCore Memory.
        # See the CancelledError/GeneratorExit handler below.
        assistant_text_acc: List[str] = []

        # The number of messages stored before this turn: the base every
        # per-message index below is computed from. Started here, read on a
        # worker, and awaited only where an index is used, so the ListEvents
        # behind it (~2ms per stored event, turn-path spec F5) no longer sits
        # in front of the model call. See `history_count.py`.
        history_count = self._start_history_count(session_manager)
        _turn_clock_call(turn_clock, "mark", "head_of_turn.history_count")

        # Arm the displayText write for this turn. The hook stores the user's
        # original message on `MessageAddedEvent` — i.e. before the model
        # call — so a turn that is stopped, dropped, or errors still has the
        # clean text to render instead of the augmented prompt the model was
        # sent. Armed UNCONDITIONALLY, including to None: the agent instance
        # is cached across turns (#741/#751), so an arm left by a previous
        # turn would otherwise fire against this one. See the end-of-turn
        # backstop below for wrappers that carry no hook.
        self._arm_display_text(
            main_agent_wrapper,
            session_id=session_id,
            user_id=user_id,
            message_index=history_count.resolve,
            display_text=original_message,
        )

        # MCP Apps PR #5: subscribe this conversation stream to the
        # app-initiated tool-event broker so a `tools/call` proxied from an
        # embedded MCP App surfaces as a tool_use/tool_result card in the
        # live thread (and any buffered while no stream was active flush
        # in here). Inert + zero-cost unless the host flag is on; removed
        # in the method-level `finally` so a dropped stream can't leak.
        app_event_queue = None
        try:
            from agents.main_agent.integrations.mcp_apps import (
                is_mcp_apps_host_enabled,
            )

            if is_mcp_apps_host_enabled():
                from apis.shared.mcp_apps.broker import (
                    get_app_tool_event_broker,
                )

                app_event_queue = get_app_tool_event_broker().add_subscriber(
                    session_id
                )
        except Exception as e:  # noqa: BLE001 - never block the stream
            logger.warning("MCP Apps broker subscribe failed: %s", e)
            app_event_queue = None

        # First-token clock state: the first model output is marked on
        # arrival, and the line is emitted on the NEXT pass (or in `finally`),
        # after that output has been yielded — never in front of it.
        first_model_output_seen = False
        first_token_emit_pending = False

        _turn_clock_call(turn_clock, "mark", "head_of_turn.rest")

        # The conversation's tail before this request appends anything (the
        # head-of-turn trims above are done). The archive write counts what
        # the turn added by finding this message again afterwards, so it can
        # place a turn that ended on a tool result with no assistant message.
        # One list read; the archive itself waits until after `done`.
        archive_anchor = tail_anchor(getattr(agent, "messages", None) or [])
        turn_archived = False
        try:
            # Get raw agent stream
            stream_kwargs: Dict[str, Any] = {}
            if invocation_state:
                stream_kwargs["invocation_state"] = invocation_state
            if cancel_signal is not None:
                stream_kwargs["cancel_signal"] = cancel_signal
            agent_stream = agent.stream_async(prompt, **stream_kwargs)

            # Process through new stream processor and format as SSE.
            #
            # The status merge sits between the two so a transition recorded
            # while the agent stream is SILENT still reaches the client — see
            # `_merge_agent_status`.
            processed_stream: AsyncGenerator[Any, None] = self._merge_agent_status(
                process_agent_stream(agent_stream),
                main_agent_wrapper,
                session_id,
                poll_side_frame=poll_side_frame,
            )

            async for event in processed_stream:
                if first_token_emit_pending:
                    first_token_emit_pending = False
                    _turn_clock_call(turn_clock, "emit_first_token")

                # A status transition the merge picked up mid-silence. It is
                # already a formatted SSE frame and describes nothing the rest
                # of this body reasons about (no message index, no metadata, no
                # persistence), so it passes straight through.
                if isinstance(event, _StatusFrame):
                    yield event.sse
                    continue

                if (
                    turn_clock is not None
                    and not first_model_output_seen
                    and event.get("type") in _FIRST_MODEL_OUTPUT_TYPES
                ):
                    first_model_output_seen = True
                    self._mark_first_model_output(turn_clock, main_agent_wrapper)
                    first_token_emit_pending = True

                # Cooperative stop. A user Stop arms a cancel on the session's
                # single-flight lease; the inference-api heartbeat observes it
                # and flips ``session_manager.cancelled``. Because a client
                # abort does not propagate through the AgentCore Runtime data
                # plane, this in-loop check is what actually ends a token-only
                # turn — StopHook only fires at tool boundaries, of which a
                # pure-chat turn has none. Raise into the dedicated stop arm
                # below, which persists the partial the user already saw, marks
                # the turn interrupted, and ends the stream cleanly so the lease
                # releases and the user's resend isn't rejected. Checked before
                # yielding so no further tokens are emitted once stop is seen;
                # we then abandon the (suspended) agent stream, which cannot
                # progress or write to Memory without a consumer.
                if getattr(session_manager, "cancelled", False):
                    logger.info(
                        "Cooperative stop observed mid-stream for session %s; ending turn",
                        session_id,
                    )
                    raise _CooperativeStopSignal()

                # Track when new assistant messages start (to associate metadata with them)
                # A model call is being retried (`TransientModelRetryStrategy`).
                # The abandoned attempt produced no message — Strands commits
                # only a completed call to history — but providers that open
                # with `messageStart` before any content (the OpenAI Responses
                # transport does so the moment the response opens) already
                # opened a slot for it. Left in place, that slot shifted every
                # later call's message id by two and put a usage-less row on a
                # message that never existed. Drop it so the retry reopens the
                # same position. Strands yields exactly one of these per retry,
                # before the next attempt's BeforeModelCallEvent fires.
                if event.get("type") == "model_retry":
                    model_retries_seen += 1
                    if per_message_metadata and per_message_metadata[-1].get("end_time") is None:
                        abandoned = per_message_metadata.pop()
                        current_assistant_message_index -= 1
                        assistant_text_acc.clear()
                        if abandoned.get("usage"):
                            # Not reachable today: usage arrives at the end of
                            # a stream, after the content that makes a failure
                            # non-retryable. Said loudly if a provider changes.
                            logger.warning(
                                "Dropped usage %s reported by an abandoned model attempt in session %s",
                                abandoned["usage"], session_id,
                            )

                if event.get("type") == "message_start":
                    role = event.get("data", {}).get("role")
                    if role == "assistant":
                        # New in-flight message — drop any leftover deltas
                        # (a prior message was completed + persisted by the
                        # append_message hook, or this is the first message).
                        assistant_text_acc.clear()
                        current_assistant_message_index += 1
                        # Record the start time for this specific assistant message
                        # This enables accurate per-message latency calculation
                        per_message_metadata.append(
                            self._new_call_slot(current_assistant_message_index + model_retries_seen)
                        )
                        logger.debug(f"📝 Assistant message {current_assistant_message_index} started at {per_message_metadata[-1]['start_time']}")

                # Track first token time per assistant message
                # This captures when the first content delta arrives for each message
                # We check for text content specifically to measure time to first TEXT token
                if event.get("type") == "content_block_delta":
                    event_data = event.get("data", {})
                    # Only track first token for text deltas (not tool use deltas)
                    # This gives accurate TTFT for actual text generation
                    if event_data.get("type") == "text" and event_data.get("text"):
                        # Capture the partial for interruption persistence.
                        assistant_text_acc.append(event_data["text"])
                        if current_assistant_message_index >= 0 and current_assistant_message_index < len(per_message_metadata):
                            text_slot = per_message_metadata[current_assistant_message_index]
                            text_slot["text_chars"] = text_slot.get("text_chars", 0) + len(event_data["text"])
                            if per_message_metadata[current_assistant_message_index]["first_token_time"] is None:
                                per_message_metadata[current_assistant_message_index]["first_token_time"] = time.time()
                                logger.info(
                                    f"📝 First TEXT token for assistant message {current_assistant_message_index} at {per_message_metadata[current_assistant_message_index]['first_token_time']:.3f}"
                                )
                                # Also update global first_token_time for the first message (backward compatibility)
                                if current_assistant_message_index == 0 and first_token_time is None:
                                    first_token_time = per_message_metadata[0]["first_token_time"]

                # What this call's output was made of, as lengths only
                # (`outputChars` on the cost row): the reasoning the model
                # streamed and the signature that tracks what it was billed.
                elif event.get("type") == "reasoning":
                    if 0 <= current_assistant_message_index < len(per_message_metadata):
                        self._count_reasoning(per_message_metadata[current_assistant_message_index], event.get("data"))

                # Note whether the agent invoked an artifact authoring
                # tool this turn. Gates the post-turn artifacts query so
                # only artifact turns pay for it.
                if not artifact_tool_invoked and event.get("type") == "tool_use":
                    tool_name = (
                        event.get("data", {}).get("tool_use", {}).get("name")
                    )
                    if tool_name in ("create_artifact", "update_artifact"):
                        artifact_tool_invoked = True

                # MCP Apps (PR #3): remember toolUseId -> tool name so a
                # later tool_result can be matched to its catalog `_meta.ui`.
                # Captured from both event flavors that carry the pairing:
                # the `tool_use` event (data.tool_use) and the
                # `content_block_start` of a tool-use block (data.toolUse).
                etype = event.get("type")
                if etype == "tool_use":
                    td = event.get("data", {}).get("tool_use", {})
                    tn = td.get("name")
                    tuid = td.get("tool_use_id") or td.get("toolUseId")
                    if tn and tuid:
                        ui_tool_use_names[tuid] = tn
                elif etype == "content_block_start":
                    bd = event.get("data", {})
                    if bd.get("type") == "tool_use":
                        tu = bd.get("toolUse", {})
                        tn = tu.get("name")
                        tuid = tu.get("toolUseId") or tu.get("tool_use_id")
                        if tn and tuid:
                            ui_tool_use_names[tuid] = tn
                        # Map block index -> toolUseId so streaming
                        # `content_block_delta`s (which carry only the index)
                        # can be attributed to a toolUseId for partial input.
                        bidx = bd.get("contentBlockIndex")
                        if tuid and bidx is not None:
                            ui_block_index_to_tool_use_id[bidx] = tuid

                # Track when assistant messages end
                if event.get("type") == "message_stop":
                    # Message complete — Strands appends it to agent.messages
                    # and the append_message hook persists it to AgentCore
                    # Memory. It is no longer "in flight", so an interruption
                    # from here on must not re-persist its text.
                    # Whether this call said anything is kept on its slot first:
                    # a turn whose final call streamed no text is an empty
                    # answer (`emptyAnswer` on the cost row, release-ledger D6).
                    call_streamed_text = any(t.strip() for t in assistant_text_acc)
                    assistant_text_acc.clear()
                    # Bedrock opens an EMPTY response with no `messageStart`:
                    # the call streams only `messageStop` + `metadata`. With no
                    # slot of its own, its usage overwrote the previous call's
                    # (which then went unbilled) and was keyed to that call's
                    # message. A stop with no open slot is therefore a call
                    # that never announced itself; give it one.
                    if not per_message_metadata or per_message_metadata[-1].get("end_time") is not None:
                        current_assistant_message_index += 1
                        per_message_metadata.append(
                            self._new_call_slot(current_assistant_message_index + model_retries_seen)
                        )
                        logger.info(
                            "Model call %d in session %s stopped without a message_start; opened its own slot",
                            current_assistant_message_index, session_id,
                        )
                    if current_assistant_message_index >= 0 and current_assistant_message_index < len(per_message_metadata):
                        per_message_metadata[current_assistant_message_index]["end_time"] = time.time()
                        per_message_metadata[current_assistant_message_index]["has_text"] = call_streamed_text
                        logger.debug(f"📝 Assistant message {current_assistant_message_index} ended")
                    # The provider declined this call and it said nothing: show
                    # the notice DeclinedAnswerHook also writes into the message,
                    # before this message_stop goes out, so the bubble is never
                    # blank (declined_answer.py).
                    if needs_declined_notice(event.get("data", {}).get("stopReason"), call_streamed_text):
                        if 0 <= current_assistant_message_index < len(per_message_metadata):
                            per_message_metadata[current_assistant_message_index]["declined"] = True
                        yield 'event: content_block_start\ndata: {"contentBlockIndex": 0, "type": "text"}\n\n'
                        yield f"event: content_block_delta\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text', 'text': DECLINED_NOTICE})}\n\n"
                        yield 'event: content_block_stop\ndata: {"contentBlockIndex": 0}\n\n'

                # Track individual metadata events (per assistant message)
                if event.get("type") == "metadata":
                    event_data = event.get("data", {})
                    # Usage arrives once per call, after its `messageStop`. Usage
                    # for a slot that already holds a finished call's usage
                    # belongs to a call that sent neither a start nor a stop;
                    # open a closed slot for it rather than overwrite the last.
                    if event_data.get("usage") and (
                        not per_message_metadata
                        or (
                            per_message_metadata[-1].get("end_time") is not None
                            and per_message_metadata[-1].get("usage")
                        )
                    ):
                        current_assistant_message_index += 1
                        orphan_slot = self._new_call_slot(current_assistant_message_index + model_retries_seen)
                        orphan_slot["end_time"] = orphan_slot["start_time"]
                        per_message_metadata.append(orphan_slot)
                        logger.info(
                            "Model call %d in session %s reported usage without a message boundary; opened its own slot",
                            current_assistant_message_index, session_id,
                        )
                    if current_assistant_message_index >= 0 and current_assistant_message_index < len(per_message_metadata):
                        msg_meta = per_message_metadata[current_assistant_message_index]

                        # Associate this metadata with the current assistant message
                        if "usage" in event_data:
                            msg_meta["usage"].update(event_data["usage"])
                        if "metrics" in event_data:
                            msg_meta["metrics"].update(event_data["metrics"])

                        # Calculate and store TTFT for this message NOW while we have timing context
                        # Use the first_token_time we captured from content_block_delta
                        # and the start_time from message_start
                        if msg_meta.get("first_token_time") and msg_meta.get("start_time"):
                            if "timeToFirstByteMs" not in msg_meta["metrics"]:
                                calculated_ttft = int((msg_meta["first_token_time"] - msg_meta["start_time"]) * 1000)
                                # For fast responses, TTFT should be at least the provider's reported latency portion
                                # If our calculated TTFT is < 10ms (event processing delay), use provider metrics
                                provider_latency = msg_meta["metrics"].get("latencyMs", 0)
                                if calculated_ttft < 10 and provider_latency > 100:
                                    # Estimate TTFT as ~30% of total latency (typical for LLM calls)
                                    msg_meta["metrics"]["timeToFirstByteMs"] = int(provider_latency * 0.3)
                                    logger.info(
                                        f"📊 Estimated TTFT for message {current_assistant_message_index}: {msg_meta['metrics']['timeToFirstByteMs']}ms (30% of {provider_latency}ms)"
                                    )
                                elif calculated_ttft >= 10:
                                    msg_meta["metrics"]["timeToFirstByteMs"] = calculated_ttft
                                    logger.info(f"📊 Calculated TTFT for message {current_assistant_message_index}: {calculated_ttft}ms")

                        # ENRICH the metadata event sent to client with our calculated TTFT
                        # This ensures the client sees accurate per-message TTFT during streaming
                        if msg_meta["metrics"].get("timeToFirstByteMs"):
                            if "metrics" not in event_data:
                                event_data["metrics"] = {}
                            event_data["metrics"]["timeToFirstByteMs"] = msg_meta["metrics"]["timeToFirstByteMs"]
                            # Update the event with enriched data for client streaming
                            event = {"type": "metadata", "data": event_data}
                            logger.info(f"📊 Enriched metadata event for client with TTFT: {msg_meta['metrics']['timeToFirstByteMs']}ms")

                        logger.debug(f"📊 Metadata for message {current_assistant_message_index}: {msg_meta['metrics']}")
                    # Also accumulate for backward compatibility
                    if "usage" in event_data:
                        accumulated_metadata["usage"].update(event_data["usage"])
                    if "metrics" in event_data:
                        accumulated_metadata["metrics"].update(event_data["metrics"])

                # Collect metadata_summary event (don't send to client as-is).
                #
                # NOTE: metadata_summary carries Strands' EventLoopMetrics
                # `accumulated_usage`, which sums each LLM call's full
                # context-size across the turn (and across the agent's
                # whole lifetime, per Strands' docs). For a 2-call tool
                # turn with call_1.input=1000 and call_2.input=2500,
                # accumulated_usage.inputTokens=3500 — but the *current*
                # context occupancy is 2500, not 3500. We deliberately do
                # NOT update accumulated_metadata["usage"] / ["metrics"]
                # from this event: stream_coordinator's accumulated_metadata
                # drives (a) the final SSE `usage` the frontend uses for
                # the context-% badge and (b) the compaction trigger —
                # both want "current context size", which the per-call
                # `metadata` events already provide via last-write-wins
                # `.update()`. Per-message cost attribution rides
                # per_message_metadata (per-call) and is unaffected.
                # We only keep the first_token_time backstop, and only for the
                # turn-level figure on the final SSE `metadata` frame: it is
                # the turn's first delta of any kind, which may belong to a
                # later call than the first, so it is never written into a
                # call's slot.
                if event.get("type") == "metadata_summary":
                    event_data = event.get("data", {})
                    if "first_token_time" in event_data:
                        first_token_time = event_data["first_token_time"]
                    # Don't yield this event to the client (will send final metadata before done)
                    continue

                # If the agent paused on an interrupt, surface one SSE event
                # per pending interrupt before the stream closes. The frontend
                # uses these to drive its prompts (OAuth popup, tool-approval
                # modal) and POSTs the user's response back to resume the turn.
                # Done before the metadata branch so the events land between
                # message_stop and the final metadata/done block. The
                # PausedTurnSnapshot is persisted once per pause regardless of
                # interrupt flavor, so any extractor's resume path can rebuild
                # the agent shape after a refresh / cache eviction.
                if event.get("type") == "done":
                    # The tool-loop guard ended this turn. Strands appended its
                    # notice as the final assistant message without streaming
                    # it, so stream it here as that message, then say why
                    # (tool_loop_guard.py). The model calls before it are
                    # metered on the normal success path below.
                    tool_loop_stop = self._tool_loop_stop(main_agent_wrapper, agent)
                    if tool_loop_stop is not None:
                        if per_message_metadata:
                            per_message_metadata[-1]["tool_loop_stop"] = tool_loop_stop.reason
                        for sse in self._tool_loop_stop_events(tool_loop_stop, session_id):
                            yield sse
                    # Last chance for a summary still in flight to reach the
                    # live view. Bounded wait; a straggler past it is left to
                    # its own persistence and shows up on reload instead.
                    for summary_sse in await self._collect_tool_summary_events(
                        tool_summary_tasks, drain_all=True
                    ):
                        yield summary_sse
                    # Last chance for a verdict queued by a tool call in the
                    # final batch: the loop above drains between agent events,
                    # and `done` may be the next one.
                    for provenance_sse in await self._drain_source_provenance_events(
                        session_id, user_id
                    ):
                        yield provenance_sse
                    # Same last chance for an extraction run in the final batch.
                    for extraction_sse in await self._drain_document_extractions(
                        session_id, user_id
                    ):
                        yield extraction_sse
                    # And for a handoff chip offered in the final batch.
                    for suggestion_sse in self._drain_handoff_suggestions(
                        session_id, user_id
                    ):
                        yield suggestion_sse
                    await self._persist_paused_turn_snapshot(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                        main_agent_wrapper=main_agent_wrapper,
                        invocation_state=invocation_state,
                    )
                    for sse in await self._extract_oauth_required_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in await self._extract_tool_approval_required_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in await self._extract_user_question_required_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in await self._extract_browser_login_required_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in await self._extract_mcp_elicitation_required_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in await self._extract_client_tool_call_events(
                        agent,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse
                    for sse in self._extract_preflight_consent_events(user_id):
                        yield sse

                # Check if this is the "done" event - send final metadata before it
                if event.get("type") == "done":
                    # Calculate end-to-end latency
                    stream_end_time = time.time()

                    # Calculate time to first token for client display
                    time_to_first_token_ms = None
                    if first_token_time:
                        time_to_first_token_ms = int((first_token_time - stream_start_time) * 1000)
                    elif accumulated_metadata.get("metrics", {}).get("timeToFirstByteMs"):
                        time_to_first_token_ms = int(accumulated_metadata["metrics"]["timeToFirstByteMs"])

                    # Send final metadata event to client with calculated TTFT
                    # This ensures the client receives the final metadata with accurate TTFT calculation
                    if accumulated_metadata.get("usage") or accumulated_metadata.get("metrics") or time_to_first_token_ms:
                        final_metadata = {"usage": accumulated_metadata.get("usage", {}), "metrics": {}}

                        # Include provider metrics if available
                        if accumulated_metadata.get("metrics"):
                            final_metadata["metrics"].update(accumulated_metadata["metrics"])

                        # Add calculated time to first token (overrides provider value if we calculated it)
                        if time_to_first_token_ms is not None:
                            final_metadata["metrics"]["timeToFirstByteMs"] = time_to_first_token_ms

                        # Add end-to-end latency to metrics for consistency
                        final_metadata["metrics"]["latencyMs"] = int((stream_end_time - stream_start_time) * 1000)

                        # The same number, named for what it means, so the live
                        # stream and a reloaded conversation agree. `latencyMs`
                        # here is the whole turn, but the PERSISTED
                        # `endToEndLatency` prefers the provider's API-call
                        # time — so a client reading that field would show one
                        # number live and a smaller one after refresh.
                        #
                        # Measured from `turn_started_at` — the moment the
                        # invocation reached the container — NOT from
                        # `stream_start_time`, which is when THIS generator
                        # began. Those diverged the moment the agent build was
                        # deferred into the stream (PR-3): the build now runs
                        # before `stream_response` is ever iterated, so
                        # `stream_start_time` excludes it. Measured on dev, a
                        # turn the user waited 7.8s for reported 2.1s.
                        final_metadata["turnDurationMs"] = int(
                            (stream_end_time - (turn_started_at or stream_start_time)) * 1000
                        )

                        # Cost: sum the FINAL usage of each assistant message in
                        # this turn and price it. We deliberately price each
                        # message independently and sum, instead of pricing
                        # the cumulative usage once, because Strands emits
                        # multiple metadata events per message (intermediate
                        # + cumulative) and the cumulative usage on the last
                        # event already includes prior messages' input
                        # tokens. Per-message pricing matches what gets
                        # persisted (one C# record per assistant message).
                        if main_agent_wrapper and hasattr(main_agent_wrapper, "model_config"):
                            model_id = main_agent_wrapper.model_config.model_id
                            # PR-5: when the static prefix carries the 1h TTL,
                            # its cache writes are billed at the 1h premium.
                            long_ttl_static_tokens = self._long_ttl_static_prefix_tokens(main_agent_wrapper, agent)
                            try:
                                turn_total = 0.0
                                turn_input_cost = 0.0
                                turn_output_cost = 0.0
                                turn_cache_read_cost = 0.0
                                turn_cache_write_cost = 0.0
                                for msg_idx, msg_meta in enumerate(per_message_metadata):
                                    msg_usage = msg_meta.get("usage") or {}
                                    if not msg_usage:
                                        continue
                                    msg_cost = await self._calculate_streaming_cost(
                                        model_id=model_id,
                                        usage=msg_usage,
                                        long_ttl_static_prefix_tokens=long_ttl_static_tokens,
                                    )
                                    if msg_cost is None:
                                        continue
                                    turn_total += msg_cost.get("total", 0.0)
                                    turn_input_cost += msg_cost.get("inputCost", 0.0)
                                    turn_output_cost += msg_cost.get("outputCost", 0.0)
                                    turn_cache_read_cost += msg_cost.get("cacheReadCost", 0.0)
                                    turn_cache_write_cost += msg_cost.get("cacheWriteCost", 0.0)
                                    logger.info(
                                        f"💰 Per-message cost (msg_idx={msg_idx}): ${msg_cost['total']:.6f} "
                                        f"for {msg_usage.get('inputTokens', 0)} input, {msg_usage.get('outputTokens', 0)} output tokens"
                                    )
                                if turn_total > 0:
                                    final_metadata["cost"] = {
                                        "total": turn_total,
                                        "inputCost": turn_input_cost,
                                        "outputCost": turn_output_cost,
                                        "cacheReadCost": turn_cache_read_cost,
                                        "cacheWriteCost": turn_cache_write_cost,
                                    }
                                    logger.info(
                                        f"💰 Turn total cost: ${turn_total:.6f} across {len(per_message_metadata)} message(s)"
                                    )
                            except Exception as cost_error:
                                logger.warning(f"Failed to calculate turn cost: {cost_error}")

                            # Surface the model's context window so the
                            # frontend session-cost badge can show "% of
                            # context used" without an extra round-trip.
                            try:
                                from apis.shared.costs.pricing_config import get_model_by_model_id
                                from apis.shared.models.context_window import resolve_context_window
                                model_record = await get_model_by_model_id(model_id)
                                max_input_tokens = (
                                    getattr(model_record, "max_input_tokens", None)
                                    if model_record is not None
                                    else None
                                )
                                # Same resolver the compaction policy uses, so the
                                # badge and the cut can never disagree about the
                                # window (#267).
                                window, _source = resolve_context_window(model_id, max_input_tokens)
                                long_context_turn = await self._resolve_long_context(
                                    main_agent_wrapper, session_manager
                                )
                                if long_context_turn is not None and long_context_turn.in_force:
                                    window = long_context_turn.window
                                if window:
                                    final_metadata["contextWindow"] = window
                                # The prompt size past which the model bills on its
                                # long-context row (Haiku 5.5: 100K at 5x). The meter
                                # names that line rather than reading it as "full".
                                threshold = getattr(model_record, "long_context_threshold_tokens", None)
                                if isinstance(threshold, int) and threshold > 0:
                                    final_metadata["longContextThreshold"] = threshold
                            except Exception as ctx_err:
                                logger.debug(f"Skipping contextWindow lookup: {ctx_err}")

                            # Per-turn context attribution, measured by
                            # ContextAttributionHook off the critical path (the
                            # split in the background, the total from the last
                            # call's billed prompt) and itemized here (skills, memory, tools by origin) —
                            # after the model has answered, memoized per agent.
                            # Partitions sum to `total`; the frontend pairs it
                            # with `contextWindow` above for free-space.
                            try:
                                from agents.main_agent.session.hooks.context_attribution import (
                                    get_context_breakdown,
                                )
                                breakdown = get_context_breakdown(agent, itemized=True)
                                if breakdown is not None:
                                    final_metadata["contextBreakdown"] = breakdown
                            except Exception as br_err:
                                logger.debug(f"Skipping contextBreakdown: {br_err}")

                        # Log cache metrics for performance monitoring
                        self._log_cache_metrics(usage=final_metadata.get("usage", {}), session_id=session_id)

                        # Send final metadata event to client (before done event)
                        final_metadata_event = {"type": "metadata", "data": final_metadata}
                        yield self._format_sse_event(final_metadata_event)

                    # Update compaction state after the final metadata event so
                    # the badge updates first, then the divider drops in. If the
                    # checkpoint advanced on this turn, emit a `compaction` SSE
                    # so the frontend can place an inline "earlier messages
                    # summarized" divider. Fires after metadata, before done.
                    #
                    # CAUTION: do NOT replace this with Strands'
                    # AgentResult.context_size / EventLoopMetrics.latest_context_size.
                    # Both return ONLY `inputTokens` from the last cycle —
                    # under Bedrock prompt caching that's the uncached
                    # suffix only, so a 50k-token fully-cached context
                    # reports ~50 (inputTokens) and hides ~49,950 in
                    # cacheReadInputTokens. Summing all three buckets
                    # below is the only correct "current context size"
                    # under caching.
                    #
                    # The sum is only correct because the buckets are
                    # disjoint. OpenAI-family models report an inclusive
                    # inputTokens and are normalized to this convention at
                    # the model seam — apis/shared/models/usage_normalization.py.
                    if hasattr(session_manager, "update_after_turn"):
                        usage = accumulated_metadata.get("usage", {})
                        total_input_tokens = (
                            usage.get("inputTokens", 0)
                            + usage.get("cacheReadInputTokens", 0)
                            + usage.get("cacheWriteInputTokens", 0)
                        )
                        if total_input_tokens > 0:
                            try:
                                current_messages = getattr(agent, "messages", None)
                                # Model-relative policy inputs: the catalog
                                # window (same lookup the badge uses — the
                                # catalog is cached) and the measured size of
                                # the conversation portion of the prompt.
                                # See docs/specs/compaction-model-relative-thresholds.md.
                                turn_context_window, long_context_threshold = await self._resolve_window_and_line(
                                    main_agent_wrapper
                                )
                                if long_context_turn is None:
                                    long_context_turn = await self._resolve_long_context(
                                        main_agent_wrapper, session_manager
                                    )
                                history_tokens = self._history_tokens_from_breakdown(agent)
                                # Without a measured split, the policy needs
                                # some figure for the system + tools prefix
                                # no cut can remove (after the turn, memoized
                                # per agent).
                                prefix_tokens = (
                                    self._prefix_tokens_estimate(agent) if history_tokens is None else None
                                )
                                compaction_result = await session_manager.update_after_turn(
                                    total_input_tokens,
                                    current_messages=current_messages,
                                    context_window=turn_context_window,
                                    history_tokens=history_tokens,
                                    model_id=getattr(
                                        getattr(main_agent_wrapper, "model_config", None), "model_id", None
                                    ),
                                    available_skill_names=_disclosed_skill_names(main_agent_wrapper),
                                    prefix_tokens=prefix_tokens,
                                    long_context_threshold=long_context_threshold,
                                    **({"long_context": long_context_turn} if long_context_turn is not None else {}),
                                )
                                # The cut (and its forced / floor_unreachable
                                # flags) belongs on the call that triggered it,
                                # whose C# row is written after this loop. Left
                                # queued, it waited on a next call that a new
                                # microVM, an agent-cache miss or an abandoned
                                # session never provides.
                                ledger_hook = getattr(main_agent_wrapper, "context_ledger_hook", None)
                                if ledger_hook is not None:
                                    ledger_hook.record_post_turn_events(session_manager)
                                logger.info(f"   Compaction state updated: {total_input_tokens:,} input tokens")
                                if compaction_result is not None:
                                    compaction_payload = {
                                        "type": "compaction",
                                        "previousCheckpoint": compaction_result.previous_checkpoint,
                                        "newCheckpoint": compaction_result.new_checkpoint,
                                        "summarizedTurns": compaction_result.summarized_turns,
                                        "inputTokens": compaction_result.input_tokens,
                                        # Additive policy fields (the SPA
                                        # validator ignores unknown keys).
                                        "contextWindow": compaction_result.context_window,
                                        "ceiling": compaction_result.ceiling,
                                        "floor": compaction_result.floor,
                                        "hardCeiling": compaction_result.hard_ceiling,
                                        "forced": compaction_result.forced,
                                        "retainedTokensEstimate": compaction_result.retained_tokens_estimate,
                                    }
                                    if compaction_result.level:
                                        compaction_payload["level"] = compaction_result.level
                                        compaction_payload["levelSource"] = compaction_result.level_source
                                    yield f"event: compaction\ndata: {json.dumps(compaction_payload)}\n\n"
                            except Exception as e:
                                logger.warning(f"Failed to update compaction state: {e}")

                # Emit one `artifact` SSE per artifact created/updated this
                # turn. Placed after the compaction emit (so it lands with
                # the other post-message_stop side-channel events) and
                # before `done`. Best-effort: a lookup failure logs and is
                # swallowed so it never breaks the live stream.
                if event.get("type") == "done" and artifact_tool_invoked:
                    # Anchor every artifact touched this turn to the turn's
                    # final assistant message. `done` lands after the last
                    # `message_stop`, so current_assistant_message_index is
                    # final here; this is the same odd-position index the
                    # post-loop block uses for per-message metadata
                    # (assistant_message_ids[-1]), which the messages
                    # endpoint re-derives as `idx` on reload.
                    initial_message_count = await history_count.resolve()
                    produced_by_message_index = (
                        initial_message_count
                        + 2 * current_assistant_message_index
                        + 1
                        if current_assistant_message_index >= 0
                        else None
                    )
                    for sse in await self._extract_artifact_events(
                        session_id=session_id,
                        user_id=user_id,
                        turn_start=turn_start_dt,
                        produced_by_message_index=produced_by_message_index,
                    ):
                        yield sse

                # Intercept legacy "error" events from stream_processor and convert to conversational format
                # This ensures errors appear as assistant messages in the chat UI
                if event.get("type") == "error":
                    error_data = event.get("data", {})
                    error_message = error_data.get("error", "An error occurred")
                    error_detail = error_data.get("detail", "")
                    error_code_str = error_data.get("code", "stream_error")
                    _record_model_read_timeout(
                        f"{error_message} {error_detail or ''}", main_agent_wrapper, session_id
                    )

                    # Map string code to ErrorCode enum
                    try:
                        error_code = ErrorCode(error_code_str)
                    except ValueError:
                        error_code = ErrorCode.STREAM_ERROR

                    # When stream_processor's force_stop classifier (in
                    # _format_force_stop_message) already produced friendly
                    # user-facing markdown — recognizable by the leading "⚠️"
                    # — pass it through unwrapped. The generic
                    # build_conversational_error_event template would
                    # otherwise wrap it in a second "⚠️ Something went
                    # wrong" + blockquote, double-marking the message and
                    # appending a ceremonial "Please try again." The
                    # unclassified "Agent force-stopped: {raw}" fallthrough
                    # has no warning prefix and still goes through the
                    # generic wrapper below.
                    recoverable = error_data.get("recoverable", False)
                    if (
                        error_code in (ErrorCode.AGENT_ERROR, ErrorCode.PROVIDER_UNAVAILABLE)
                        and error_message
                        and error_message.lstrip().startswith("⚠️")
                    ):
                        metadata: Optional[Dict[str, Any]] = (
                            {"session_id": session_id} if session_id else None
                        )
                        conv_error_event = ConversationalErrorEvent(
                            code=error_code,
                            message=error_message,
                            recoverable=recoverable,
                            metadata=metadata,
                        )
                    else:
                        # Create a synthetic exception for build_conversational_error_event
                        synthetic_error = Exception(
                            f"{error_message}: {error_detail}" if error_detail else error_message
                        )

                        # Build conversational error event
                        conv_error_event = build_conversational_error_event(
                            code=error_code,
                            error=synthetic_error,
                            session_id=session_id,
                            recoverable=recoverable,
                        )

                    # Either classifier may have recognized a provider outage
                    # (a raised error arrives here as STREAM_ERROR and is
                    # reclassified by the builder), so check the built event.
                    if conv_error_event.code == ErrorCode.PROVIDER_UNAVAILABLE:
                        conv_error_event = await _describe_provider_outage(
                            conv_error_event, main_agent_wrapper
                        )

                    if error_code == ErrorCode.MAX_TOKENS:
                        # No verbose assistant bubble for truncation. The model
                        # stream already emitted its own message_stop
                        # (stopReason max_tokens) for the partial, so do NOT
                        # emit a second synthetic message_stop here — a
                        # duplicate with no active builder flips the client
                        # parser into an error state and drops the
                        # stream_error below. Just emit the stream_error
                        # signal (frontend shows the inline "response length
                        # limit reached" notice + Continue on the partial) and
                        # done; `done` finalizes any still-open builder.
                        yield conv_error_event.to_sse_format()
                        # Durable marker so the Continue affordance survives a
                        # page refresh (the partial itself is already in
                        # AgentCore Memory). Best-effort; never blocks the
                        # stream. Cleared at the start of the next non-resume
                        # turn (see invocations route).
                        try:
                            from apis.shared.sessions.metadata import set_truncated_turn
                            await set_truncated_turn(session_id, user_id)
                        except Exception as marker_err:
                            logger.error(
                                "max_tokens: failed to persist truncated_turn marker for session %s: %s",
                                session_id, marker_err, exc_info=True,
                            )
                        # A truncated turn is a SUCCESSFUL read of this turn's
                        # attachments — the model consumed the documents and
                        # then ran out of output budget. Clear the write-ahead
                        # marker here too, or the "Continue" turn would re-send
                        # documents that are already in the model's context.
                        # (This branch `return`s below, so the clear on the
                        # normal success path is never reached.)
                        try:
                            from apis.shared.sessions.metadata import clear_pending_attachments
                            await clear_pending_attachments(session_id, user_id)
                        except Exception as marker_err:
                            logger.error(
                                "max_tokens: failed to clear pending attachments for session %s: %s",
                                session_id, marker_err, exc_info=True,
                            )
                        yield "event: done\ndata: {}\n\n"
                    else:
                        # Other errors still surface as a conversational
                        # assistant message in the chat.
                        yield f'event: message_start\ndata: {{"role": "assistant"}}\n\n'
                        yield f'event: content_block_start\ndata: {{"contentBlockIndex": 0, "type": "text"}}\n\n'
                        yield f"event: content_block_delta\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text', 'text': conv_error_event.message})}\n\n"
                        yield f'event: content_block_stop\ndata: {{"contentBlockIndex": 0}}\n\n'
                        yield f'event: message_stop\ndata: {{"stopReason": "error"}}\n\n'
                        yield conv_error_event.to_sse_format()
                        yield "event: done\ndata: {}\n\n"

                    # Persist error messages to session.
                    #
                    # SKIP for max_tokens: Strands already appended the recovered
                    # partial assistant turn to agent.messages and the
                    # MessageAddedEvent hook persisted it to AgentCore Memory
                    # before the exception propagated; the user turn was
                    # persisted at turn start by the normal hook. Re-persisting
                    # here would duplicate the user turn and add a SECOND
                    # consecutive assistant message, breaking Bedrock role
                    # alternation for the follow-up "Continue" turn. The error
                    # explanation stays a live-only UI affordance for this turn.
                    if error_code == ErrorCode.MAX_TOKENS:
                        logger.info(
                            f"max_tokens: skipping error re-persist for session {session_id} "
                            f"(Strands already committed the recovered partial turn)"
                        )
                    else:
                        # Persist ONLY the assistant turn. The user turn was
                        # already persisted at turn start by Strands'
                        # MessageAddedEvent hook (any error event reaching
                        # this in-loop handler was emitted from inside
                        # ``process_agent_stream``, after the agent stream
                        # began iterating). Re-persisting the user turn
                        # would either duplicate it or cause AgentCore
                        # Memory to reject the conflicting write and drop
                        # the assistant message along with it.
                        #
                        # Persist what the user saw live: PR #388's
                        # double-wrap fix above means ``conv_error_event.message``
                        # is the un-wrapped friendly text for classified
                        # AGENT_ERROR cases (leading "⚠️") and the wrapped
                        # template for everything else — same string the
                        # content_block_delta below yields to the SSE
                        # stream. Persisting it keeps live and
                        # refresh-hydrated views in sync.
                        #
                        # Alternation guard: if the turn already ended with a
                        # dangling assistant turn (an in-flight toolUse, or a
                        # prior synthetic error), appending another assistant
                        # message would create two consecutive assistant turns
                        # and brick the session under Bedrock's strict
                        # alternation rule. Passing the tail role makes
                        # persist_synthetic_messages drop the write in that case
                        # (the error stays a live-only UI affordance for this
                        # turn, mirroring the max_tokens path above).
                        try:
                            from agents.main_agent.session.persistence import persist_synthetic_messages
                            from agents.main_agent.session.session_factory import SessionFactory

                            persist_session_manager = SessionFactory.create_session_manager(
                                session_id=session_id,
                                user_id=user_id,
                                caching_enabled=False,
                                memory_extraction=_memory_extraction_of(main_agent_wrapper),
                            )
                            persist_synthetic_messages(
                                persist_session_manager,
                                session_id,
                                [("assistant", conv_error_event.message)],
                                last_persisted_role=self._last_persisted_role(agent),
                            )
                        except Exception as persist_error:
                            logger.error(f"Failed to persist intercepted error to session: {persist_error}", exc_info=True)

                    # The calls this turn completed before the error were
                    # billed by the provider; meter them, since the `return`
                    # below skips the post-loop block that otherwise would.
                    # After the persist above, so the error reply is in place
                    # at the message id a failed call's usage is keyed to.
                    turn_usage_recorded = True
                    await self._record_failed_turn_usage(
                        session_id=session_id,
                        user_id=user_id,
                        main_agent_wrapper=main_agent_wrapper,
                        history_count=history_count,
                        per_message_metadata=per_message_metadata,
                        accumulated_metadata=accumulated_metadata,
                        stream_start_time=stream_start_time,
                        first_token_time=first_token_time,
                        turn_started_at=turn_started_at,
                        citations=citations,
                        turn_agent_id=turn_agent_id,
                        turn_project_id=turn_project_id,
                        turn_attachment_plan=turn_attachment_plan,
                        turn_pasted_chars=turn_pasted_chars,
                    )

                    turn_archived = True
                    await self._archive_failed_turn(
                        agent=agent,
                        archive_anchor=archive_anchor,
                        history_count=history_count,
                        session_id=session_id,
                        user_id=user_id,
                        original_message=original_message,
                        turn_agent_id=turn_agent_id,
                        turn_project_id=turn_project_id,
                    )

                    # Skip the original error event and exit the loop - we've handled the error
                    return

                # Mid-turn steering: ack any follow-up the SteeringHook
                # injected at a tool boundary and has since confirmed in
                # history. Drained *before* this event is yielded rather than
                # after, so an injection confirmed on the turn's final tool
                # batch still lands ahead of `done` — the SPA gates events on
                # the stream state and drops anything past it. Ordering is
                # unaffected for every other case: the frame still follows the
                # `tool_result` events of the batch it rode.
                # See docs/specs/mid-turn-steering.md.
                for steering_sse in self._drain_steering_events(
                    main_agent_wrapper, session_id
                ):
                    yield steering_sse

                # Live narration: the status hook records model-call and
                # tool-call boundaries from inside Strands' event loop, which
                # has no route to the SSE stream. Drained here, before the
                # event it precedes is yielded.
                #
                # `_merge_agent_status` has usually taken these already and
                # this finds nothing — it is kept because a transition
                # recorded in the gap between the merge's last poll and this
                # event still lands in order.
                for status_sse in self._drain_agent_status_events(
                    main_agent_wrapper, session_id
                ):
                    yield status_sse

                # Tool-batch summaries: start a Nova Micro side-channel task
                # for each batch that just closed, then harvest whichever
                # earlier tasks have finished. Non-blocking in both
                # directions — the agent stream never waits on Nova.
                self._spawn_tool_summary_tasks(
                    main_agent_wrapper, session_id, user_id, tool_summary_tasks,
                    summarize=turn_tool_summaries,
                )
                for summary_sse in await self._collect_tool_summary_events(
                    tool_summary_tasks
                ):
                    yield summary_sse

                # Source provenance: `verify_sources` parked its verdicts on the
                # broker because a tool result is the Converse payload and the
                # quote, locator and method must not reach the cacheable prefix
                # (docs/specs/source-provenance-verification.md §8). Drained on
                # the same pass as the summaries, and persisted here, so a
                # dropped connection still leaves the `SRCV#` row a reload reads.
                for provenance_sse in await self._drain_source_provenance_events(
                    session_id, user_id
                ):
                    yield provenance_sse

                # Structured extraction: `document_extract` parked its rows on
                # its own broker for the same reason — a tool result is the
                # Converse payload, and the quotes, locators and the rendered
                # table must not reach the cacheable prefix
                # (docs/specs/structured-extraction.md §9). Drained on the same
                # pass, so the table appears while the turn continues.
                for extraction_sse in await self._drain_document_extractions(
                    session_id, user_id
                ):
                    yield extraction_sse

                # The action audit (proactive-trust §7.3): an audited call's
                # `tool_result` frame says so, for the harness's write count, and
                # every call's frame names its catalog tool (`source`), for the
                # worker's open-loop check. The SPA, the TUI and the iOS app
                # ignore both. A dictionary lookup, and only on an unattended run's frames.
                if event.get("type") == "tool_result" and invocation_state:
                    _mark_audited(event, invocation_state)

                # Format as SSE event and yield (including done event after metadata)
                sse_event = self._format_sse_event(event)
                yield sse_event

                # Suggested handoffs: `suggest_handoff` parked its chip on its
                # broker (a tool has no route to the stream). Drained after the
                # event, so the chip follows the `tool_result` that made it
                # (handoffs spec §4.4). The row is already written, so a dropped
                # connection costs only the live chip; a reload replays it.
                for suggestion_sse in self._drain_handoff_suggestions(
                    session_id, user_id
                ):
                    yield suggestion_sse

                # MCP Apps PR #5: interleave any app-initiated tool events
                # (a `tools/call` proxied from an embedded App, dispatched
                # out-of-band on /mcp-apps/proxy-call) into the live thread.
                # Non-blocking drain — never waits on the agent stream.
                if app_event_queue is not None:
                    from apis.shared.mcp_apps.broker import (
                        get_app_tool_event_broker,
                    )

                    for app_ev in get_app_tool_event_broker().drain(
                        app_event_queue
                    ):
                        yield self._format_sse_event(app_ev)

                # MCP Apps (PR #3): if this tool_result belongs to a
                # UI-bearing tool, fetch its `ui://` resource via
                # `resources/read` and emit a `ui_resource` SSE right after
                # the tool_result it correlates to (toolUseId ties them).
                # Inert + zero-cost unless the host flag is on; best-effort
                # so a fetch failure never breaks the live stream.
                if event.get("type") == "tool_result":
                    for sse in await self._extract_ui_resource_events(
                        event,
                        ui_tool_use_names,
                        ui_resource_emitted,
                        session_id=session_id,
                        user_id=user_id,
                    ):
                        yield sse

                # MCP Apps (streaming tool input): mount a UI tool's frame at
                # its `content_block_start` — BEFORE the model streams the
                # tool's arguments — so the App's bridge is live for the
                # progressive `ui_tool_input_partial` stream below. Deduped vs
                # the `tool_result` path above by `ui_resource_emitted`.
                elif event.get("type") == "content_block_start":
                    bd = event.get("data", {})
                    if bd.get("type") == "tool_use":
                        tu = bd.get("toolUse", {})
                        tuid = tu.get("toolUseId") or tu.get("tool_use_id")
                        tname = ui_tool_use_names.get(tuid) if tuid else None
                        # Header-only shell FIRST (instant, no resources/read)
                        # so the App frame's header + shimmer replace the tool
                        # rail with no flash; the full html-bearing resource
                        # follows below and mounts the iframe.
                        for sse in self._emit_ui_app_header_for_tool(
                            tname, tuid, ui_header_emitted, user_id=user_id
                        ):
                            yield sse
                        for sse in await self._emit_ui_resource_for_tool(
                            tname,
                            tuid,
                            ui_resource_emitted,
                            session_id=session_id,
                            user_id=user_id,
                        ):
                            yield sse

                # Accumulate streamed `toolUse.input` fragments and emit a
                # healed `ui_tool_input_partial` per delta — only for tools
                # whose frame we actually mounted (a cheap dict-miss otherwise).
                elif event.get("type") == "content_block_delta":
                    bd = event.get("data", {})
                    frag = bd.get("input")
                    if bd.get("type") == "tool_use" and isinstance(frag, str):
                        tuid = ui_block_index_to_tool_use_id.get(
                            bd.get("contentBlockIndex")
                        )
                        if tuid and tuid in ui_resource_emitted:
                            ui_partial_input_acc[tuid] = (
                                ui_partial_input_acc.get(tuid, "") + frag
                            )
                            for sse in self._emit_tool_input_partial(
                                tuid, ui_partial_input_acc[tuid]
                            ):
                                yield sse

            # Calculate end-to-end latency (fallback if done event wasn't received)
            stream_end_time = time.time()

            # Flush buffered messages (turn-based session manager)
            # Note: In cloud mode with AgentCoreMemorySessionManager, the base manager's hooks
            # persist messages directly, so flush() typically returns None. This is expected.
            message_id = self._flush_session(session_manager)

            logger.info(f"💾 Flush returned message_id: {message_id}")

            # OPTIMIZATION: Calculate assistant message indices from message structure
            # Instead of querying AgentCore Memory (which adds 80-250ms latency),
            # we use the turn structure to calculate where assistant messages are.
            #
            # Turn structure (Converse API pattern):
            # - Position 0 (relative): user message
            # - Position 1 (relative): assistant message
            # - Position 2 (relative): user message (tool results) - if tools were used
            # - Position 3 (relative): assistant message - if tools were used
            # - ... continues alternating
            #
            # So assistant messages are at ODD relative positions: 1, 3, 5, ...
            # Absolute positions: initial_count + 1, initial_count + 3, initial_count + 5, ...
            #
            # This eliminates the need for post-stream AgentCore Memory queries!
            num_assistant_messages = current_assistant_message_index + 1 if current_assistant_message_index >= 0 else 0
            initial_message_count = await history_count.resolve()

            # Calculate assistant message absolute indices using the turn structure pattern
            # Assistant messages are at odd positions: initial_count + 1, initial_count + 3, ...
            assistant_message_ids = [
                initial_message_count + (2 * i + 1)  # Odd positions: 1, 3, 5, ...
                for i in range(num_assistant_messages)
            ]

            # Get final count for logging
            final_count = session_manager.message_count if hasattr(session_manager, "message_count") else None

            logger.info(
                f"📊 Stream-based message tracking: "
                f"initial_count={initial_message_count}, "
                f"final_count={final_count}, "
                f"num_assistant_messages={num_assistant_messages}, "
                f"calculated_indices={assistant_message_ids}"
            )

            # Verify our calculation matches the actual final count
            # Expected: initial + 1 (user) + num_assistant * 2 - 1 (last assistant has no following tool result)
            # Simplified: initial + 2 * num_assistant
            if final_count is not None:
                expected_messages = 2 * num_assistant_messages  # user + assistant pairs
                actual_messages_added = final_count - initial_message_count
                if actual_messages_added != expected_messages:
                    logger.warning(
                        f"⚠️ Message count mismatch! "
                        f"Expected {expected_messages} messages added, but got {actual_messages_added}. "
                        f"Indices may be incorrect."
                    )

            # Set message_id to the last assistant message for backward compatibility
            if assistant_message_ids:
                message_id = assistant_message_ids[-1]

            # From here on the turn's usage is this block's to record, so a
            # coordinator exception after this point must not re-meter it in
            # the `except` arm below.
            turn_usage_recorded = True

            # The user can delete the conversation while it streams (#1764).
            # Its delete cleanup has already run by then, so the session writes
            # below would only leave records behind for a conversation that is
            # gone. Cost rows are still written: the turn was billed either way.
            from apis.shared.sessions.metadata import session_is_deleted

            session_deleted = await session_is_deleted(session_id, user_id)
            if session_deleted:
                logger.warning(
                    "Session %s was deleted during the turn; skipping post-turn session writes",
                    session_id,
                )
            else:
                # Update session metadata (for last_model, message_count, etc.)
                await self._update_session_metadata(
                    session_id=session_id,
                    user_id=user_id,
                    message_id=message_id,  # May be None if no assistant messages
                    agent=main_agent_wrapper,  # Use wrapper instead of internal agent
                )

            # Store message-level metadata for assistant messages created during this stream
            # Use individual per-message metadata if we tracked it, otherwise fallback to accumulated
            message_ids_to_store = assistant_message_ids if assistant_message_ids else ([message_id] if message_id is not None else [])

            if message_ids_to_store:
                turn_outcome, empty_answer = self._completed_turn_outcome(agent, per_message_metadata)
                await self._store_turn_call_metadata(
                    session_id=session_id,
                    user_id=user_id,
                    main_agent_wrapper=main_agent_wrapper,
                    calls=list(enumerate(message_ids_to_store)),
                    per_message_metadata=per_message_metadata,
                    accumulated_metadata=accumulated_metadata,
                    stream_start_time=stream_start_time,
                    stream_end_time=stream_end_time,
                    first_token_time=first_token_time,
                    turn_started_at=turn_started_at,
                    citations=citations,
                    turn_agent_id=turn_agent_id,
                    turn_project_id=turn_project_id,
                    turn_attachment_plan=turn_attachment_plan,
                    turn_pasted_chars=turn_pasted_chars,
                    outcome=turn_outcome,
                    empty_answer=empty_answer,
                )

            # displayText backstop. `DisplayTextHook` normally wrote this at
            # append time, which is the write that matters — it is the only
            # one an interrupted turn ever reaches. This runs only when that
            # didn't happen: a wrapper with no hook (voice, tests), or a
            # failed write. Skipped otherwise, so the normal path still makes
            # exactly one put.
            if original_message and not session_deleted and not self._display_text_written(main_agent_wrapper):
                user_message_index = initial_message_count  # User message is first in this turn
                try:
                    from apis.shared.sessions.metadata import store_user_display_text
                    await store_user_display_text(
                        session_id=session_id,
                        user_id=user_id,
                        message_id=user_message_index,
                        display_text=original_message,
                    )
                    logger.info(f"💾 Stored displayText for user message {user_message_index}")
                except Exception as e:
                    logger.error(f"Failed to store user displayText: {e}", exc_info=True)

            # The turn produced an answer, so Bedrock read whatever this turn
            # attached — drop the write-ahead marker the invocations route set
            # before the model call. Reaching here IS the success condition:
            # every failure arm (in-loop stream_error, cooperative stop,
            # disconnect, coordinator exception) either `return`s above or
            # jumps to an `except` below, leaving the marker in place so the
            # next turn can re-send the attachments the model never saw. See
            # `set_pending_attachments` for the full lifecycle.
            if not session_deleted:
                try:
                    from apis.shared.sessions.metadata import clear_pending_attachments
                    await clear_pending_attachments(session_id, user_id)
                except Exception as e:
                    logger.error(f"Failed to clear pending attachments: {e}", exc_info=True)

            # Same reasoning, applied to the interrupted-turn marker: a turn
            # that reached here produced a COMPLETE answer, so it was not
            # interrupted — whatever the client signalled.
            #
            # WHY THE MARKER CAN BE HERE AT ALL. The client's Stop writes
            # `lastTurnInterrupted` immediately (app-api, `source=client_signal`),
            # but the server only observes the armed cancel on the lease
            # heartbeat, which sleeps LEASE_HEARTBEAT_SECONDS (10s) BEFORE its
            # first check. A turn that finishes inside that window races the
            # first tick and wins: the stream completes normally and the
            # cooperative-stop arm never runs, leaving a marker that describes
            # a turn which was never actually cut short.
            #
            # Left in place, the NEXT turn pops it and prepends
            # `_build_interruption_note("user_stopped")`, telling the model
            # that its own complete reply "was the partial that was delivered"
            # and to treat it as rejected feedback. Every clause of that is
            # false, and it measurably steers the next answer. Observed in dev
            # on 2026-09-02: Stop at 2.6s on a 10.4s turn, full answer
            # persisted, and the follow-up turn logged
            # "Cleared interrupted_turn ... (reason=user_stopped)".
            #
            # Narrowing the heartbeat interval does NOT fix this — any turn
            # shorter than one tick is unstoppable no matter how the ticks are
            # spaced, so the marker has to be reconciled against what actually
            # happened. That is what this does. The real interruption arms
            # below re-set it after persisting their partial, so a genuine
            # interruption is unaffected.
            if not session_deleted:
                try:
                    from apis.shared.sessions.metadata import clear_interrupted_turn
                    await clear_interrupted_turn(session_id, user_id)
                except Exception as e:
                    logger.error(f"Failed to clear stale interrupted_turn: {e}", exc_info=True)

            # Conversation search's archive (docs/specs/conversation-search.md
            # §4): one S3 object per turn, written in a background task. Last,
            # and never awaited, so it cannot delay anything above; `done`
            # went to the client before this block began. A paused turn is
            # archived too and re-archived under the same key when it resumes.
            # Placed by counting what this request appended, never from
            # `message_id`: a turn that ends on a tool result has no assistant
            # message, and `message_id` then falls back to the session
            # manager's stale per-instance count (it once landed a resume on
            # the previous turn's key).
            # Set even when the session was deleted, so the failure arms below
            # don't archive the turn either.
            turn_archived = True
            if not session_deleted:
                try:
                    from apis.shared.conversation_archive.live import schedule_turn_archive
                    archive_messages = getattr(agent, "messages", None) or []
                    schedule_turn_archive(
                        messages=archive_messages,
                        user_id=user_id,
                        session_id=session_id,
                        turn_first_index=initial_message_count,
                        appended_count=appended_since(archive_messages, archive_anchor),
                        original_message=original_message,
                        project_id=turn_project_id,
                        assistant_id=turn_agent_id,
                    )
                except Exception as e:
                    logger.error(f"Failed to schedule conversation archive write: {e}", exc_info=True)

        except _CooperativeStopSignal:
            # Deliberate user Stop observed mid-stream (see the in-loop check).
            # Unlike the CancelledError/GeneratorExit backstop below — which
            # fires only when a client disconnect actually reaches this process
            # — this path runs even when the client is still connected, because
            # the stop was signalled out-of-band via the lease. Persist the
            # partial the user already saw and mark the turn interrupted
            # (user_stopped), then end the SSE stream cleanly rather than
            # re-raising, so a still-connected client sees a proper close and
            # the route's finally releases the lease.
            meter_usage = not turn_usage_recorded
            turn_usage_recorded = True
            await self._persist_interruption(
                agent=agent,
                session_id=session_id,
                user_id=user_id,
                partial_text="".join(assistant_text_acc),
                main_agent_wrapper=main_agent_wrapper,
                accumulated_metadata=accumulated_metadata,
                history_count=history_count,
                current_assistant_message_index=current_assistant_message_index,
                stream_start_time=stream_start_time,
                first_token_time=first_token_time,
                reason="user_stopped",
                per_message_metadata=per_message_metadata,
                original_message=original_message,
                archive_appended_count=(
                    None if turn_archived
                    else appended_since(getattr(agent, "messages", None) or [], archive_anchor)
                ),
                turn_started_at=turn_started_at,
                citations=citations,
                turn_agent_id=turn_agent_id,
                turn_project_id=turn_project_id,
                turn_attachment_plan=turn_attachment_plan,
                turn_pasted_chars=turn_pasted_chars,
                meter_usage=meter_usage,
                model_retries=model_retries_seen,
                session_manager=session_manager,
            )
            # Terminal frames so any still-connected client ends cleanly; the
            # SPA already stopped rendering on Stop, so this is belt-and-braces.
            yield 'event: message_stop\ndata: {"stopReason": "stopped"}\n\n'
            yield "event: done\ndata: {}\n\n"
            # No re-raise: the turn ended on purpose.
        except (asyncio.CancelledError, GeneratorExit):
            # Client interruption: Stop click, page refresh, or dropped
            # socket. Depending on where the generator is suspended when the
            # disconnect lands, Starlette's teardown surfaces here as either
            # CancelledError (cancellation delivered at an inner `await`,
            # e.g. while waiting on model tokens — the common case) or
            # GeneratorExit (thrown at a `yield` via `aclose()`). Both
            # subclass BaseException, so the `except Exception` below never
            # sees them — without this arm the partial is lost and the turn
            # stays an orphan user message. This server-side arm is the
            # BEST-EFFORT BACKSTOP (disconnect propagation through the
            # AgentCore Runtime data plane is not guaranteed in cloud); the
            # authoritative intent signal is the SPA's stop-signal endpoint
            # on app-api. Persist the partial the user already saw + mark the
            # turn, then RE-RAISE so teardown unwinds normally.
            # `connection_lost` is the fallback reason; a `user_stopped`
            # client signal, if it lands, wins via reason precedence in
            # set_interrupted_turn.
            # A disconnect can land while the success block or a failure arm
            # is already writing this turn's cost rows; never meter twice.
            meter_usage = not turn_usage_recorded
            turn_usage_recorded = True
            await self._persist_interruption(
                agent=agent,
                session_id=session_id,
                user_id=user_id,
                partial_text="".join(assistant_text_acc),
                main_agent_wrapper=main_agent_wrapper,
                accumulated_metadata=accumulated_metadata,
                history_count=history_count,
                current_assistant_message_index=current_assistant_message_index,
                stream_start_time=stream_start_time,
                first_token_time=first_token_time,
                per_message_metadata=per_message_metadata,
                original_message=original_message,
                archive_appended_count=(
                    None if turn_archived
                    else appended_since(getattr(agent, "messages", None) or [], archive_anchor)
                ),
                turn_started_at=turn_started_at,
                citations=citations,
                turn_agent_id=turn_agent_id,
                turn_project_id=turn_project_id,
                turn_attachment_plan=turn_attachment_plan,
                turn_pasted_chars=turn_pasted_chars,
                meter_usage=meter_usage,
                model_retries=model_retries_seen,
                session_manager=session_manager,
            )
            raise
        except Exception as e:
            # Handle errors with emergency flush
            logger.error(f"Error in stream_response: {e}")
            import traceback

            logger.error(f"Traceback: {traceback.format_exc()}")

            # Emergency flush: save buffered messages before losing them
            self._emergency_flush(session_manager)

            # This handler catches exceptions from stream_coordinator's own
            # loop body (e.g. interrupt extraction, artifact lookup,
            # metadata calculation). Exceptions from inside the agent
            # stream are caught one level down by process_agent_stream's
            # own `except Exception` and yielded as STREAM_ERROR events
            # — the in-loop branch above handles those. See
            # test_force_stop_persistence.py:217-235 for the trace path.
            # Coordinator-internal failures don't carry Bedrock-y patterns
            # the force_stop classifier could match, so use the generic
            # STREAM_ERROR template directly.
            error_event = build_conversational_error_event(code=ErrorCode.STREAM_ERROR, error=e, session_id=session_id, recoverable=True)

            # Emit message events so error appears in chat
            yield f'event: message_start\ndata: {{"role": "assistant"}}\n\n'
            yield f'event: content_block_start\ndata: {{"contentBlockIndex": 0, "type": "text"}}\n\n'
            yield f"event: content_block_delta\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text', 'text': error_event.message})}\n\n"
            yield f'event: content_block_stop\ndata: {{"contentBlockIndex": 0}}\n\n'
            yield f'event: message_stop\ndata: {{"stopReason": "error"}}\n\n'
            yield error_event.to_sse_format()
            yield "event: done\ndata: {}\n\n"

            # Persist ONLY the assistant turn. Same reasoning as the
            # AGENT_ERROR path above — the user turn was already persisted
            # at turn start by Strands' MessageAddedEvent hook. The same
            # alternation guard applies: skip the write if the tail is
            # already an assistant turn so we never append a second
            # consecutive assistant message.
            try:
                from agents.main_agent.session.persistence import persist_synthetic_messages
                from agents.main_agent.session.session_factory import SessionFactory

                persist_session_manager = SessionFactory.create_session_manager(
                    session_id=session_id,
                    user_id=user_id,
                    caching_enabled=False,
                    memory_extraction=_memory_extraction_of(main_agent_wrapper),
                )
                persist_synthetic_messages(
                    persist_session_manager,
                    session_id,
                    [("assistant", error_event.message)],
                    last_persisted_role=self._last_persisted_role(agent),
                )
            except Exception as persist_error:
                logger.error(f"Failed to persist stream error to session: {persist_error}")

            # Same metering as the in-loop error arm, unless the success
            # block (or that arm) already took this turn's usage.
            if not turn_usage_recorded:
                turn_usage_recorded = True
                await self._record_failed_turn_usage(
                    session_id=session_id,
                    user_id=user_id,
                    main_agent_wrapper=main_agent_wrapper,
                    history_count=history_count,
                    per_message_metadata=per_message_metadata,
                    accumulated_metadata=accumulated_metadata,
                    stream_start_time=stream_start_time,
                    first_token_time=first_token_time,
                    turn_started_at=turn_started_at,
                    citations=citations,
                    turn_agent_id=turn_agent_id,
                    turn_project_id=turn_project_id,
                    turn_attachment_plan=turn_attachment_plan,
                    turn_pasted_chars=turn_pasted_chars,
                )
            if not turn_archived:
                turn_archived = True
                await self._archive_failed_turn(
                    agent=agent,
                    archive_anchor=archive_anchor,
                    history_count=history_count,
                    session_id=session_id,
                    user_id=user_id,
                    original_message=original_message,
                    turn_agent_id=turn_agent_id,
                    turn_project_id=turn_project_id,
                )
        finally:
            # The first model output was the stream's last event (or the turn
            # ended right after it): emit now rather than never.
            if first_token_emit_pending:
                _turn_clock_call(turn_clock, "emit_first_token")

            # MCP Apps PR #5: always release the broker subscription —
            # covers normal completion, the in-loop error `return`, and
            # the except path, so a dropped stream never leaks a queue.
            if app_event_queue is not None:
                try:
                    from apis.shared.mcp_apps.broker import (
                        get_app_tool_event_broker,
                    )

                    get_app_tool_event_broker().remove_subscriber(
                        session_id, app_event_queue
                    )
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "MCP Apps broker unsubscribe failed", exc_info=True
                    )

            # Same contract for the provenance broker: anything still queued
            # when the stream ends is already persisted as a `SRCV#` row, so
            # dropping it here loses nothing and leaves no residue for the next
            # turn on this conversation to emit out of order.
            try:
                from apis.shared.files.provenance_broker import discard_provenance

                discard_provenance(user_id, session_id)
            except Exception:  # noqa: BLE001
                logger.debug("source provenance discard failed", exc_info=True)

            # Same for handoff chips: the `HANDOFF#` row is what a reload reads.
            try:
                from apis.shared.handoff.suggestions import discard_suggestions

                discard_suggestions(user_id, session_id)
            except Exception:  # noqa: BLE001
                logger.debug("handoff suggestion discard failed", exc_info=True)

            # Stop the turn's analyze_spreadsheet sandbox (#259). The agent's
            # AfterInvocationEvent normally does this; a dropped client can
            # skip it, so release here too. Idempotent.
            try:
                sandbox_hook = getattr(main_agent_wrapper, "analyze_sandbox_hook", None)
                if sandbox_hook is not None:
                    await sandbox_hook.release()
            except Exception:  # noqa: BLE001
                logger.debug("analyze sandbox release failed", exc_info=True)

    @staticmethod
    def _completed_turn_outcome(
        agent: Any, per_message_metadata: List[Dict[str, Any]]
    ) -> Tuple[str, bool]:
        """``(outcome, empty_answer)`` for a turn that reached the success path.

        A turn that paused for the user (OAuth consent, an approval, a
        question, a browser sign-in) is ``paused``, never an empty answer: its
        last call ends on the tool use the user is now answering, which is the
        normal shape of a pause. Any other turn is ``completed``, and an empty
        answer when its final model call streamed no text — the failure the
        eval harness found on dev 2026-10-30, a turn whose last visible words
        were a tool preamble ("Now let me verify:") and whose final call said
        nothing. Read off facts already in memory, after the stream.
        """
        interrupt_state = getattr(agent, "_interrupt_state", None)
        if interrupt_state is not None and getattr(interrupt_state, "activated", False) is True:
            return "paused", False
        final_call = per_message_metadata[-1] if per_message_metadata else None
        # The tool-loop guard ended it: a turn that never converged is an
        # error, not an empty answer (its final call asked for tools).
        if final_call is not None and final_call.get("tool_loop_stop"):
            return "error", False
        # A call the provider declined is not the empty-answer defect: the
        # user saw the declined notice, and the model chose not to answer.
        empty = final_call is not None and not final_call.get("has_text") and not final_call.get("declined")
        return "completed", empty

    @staticmethod
    def _tool_loop_stop(main_agent_wrapper: Any, agent: Any) -> Optional[ToolLoopStop]:
        """The guard's stop for this turn, if it ended it.

        Only when the notice is really the conversation's last message: the
        guard can also set ``end_turn`` on a batch that then paused on an
        interrupt, where Strands returns before reading it.
        """
        hook = getattr(main_agent_wrapper, "tool_loop_guard_hook", None)
        stop = getattr(hook, "stopped", None)
        if not isinstance(stop, ToolLoopStop):
            return None
        messages = getattr(agent, "messages", None) or []
        last = messages[-1] if messages else None
        if not isinstance(last, dict) or last.get("role") != "assistant":
            return None
        texts = [b.get("text") for b in last.get("content") or () if isinstance(b, dict)]
        if texts != [stop.notice]:
            return None
        return stop

    @staticmethod
    def _tool_loop_stop_events(stop: ToolLoopStop, session_id: Optional[str]) -> List[str]:
        """The notice as an assistant message, then a ``tool_loop_limit`` stream_error.

        The same frames as the conversational error arm, with the stop reason
        Strands recorded (``end_turn``), because the notice is persisted as an
        ordinary message and a reload shows it as one.
        """
        metadata: Dict[str, Any] = stop.metadata()
        if session_id:
            metadata["session_id"] = session_id
        error_event = ConversationalErrorEvent(
            code=ErrorCode.TOOL_LOOP_LIMIT,
            message=stop.notice,
            recoverable=True,
            metadata=metadata,
        )
        return [
            'event: message_start\ndata: {"role": "assistant"}\n\n',
            'event: content_block_start\ndata: {"contentBlockIndex": 0, "type": "text"}\n\n',
            f"event: content_block_delta\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text', 'text': stop.notice})}\n\n",
            'event: content_block_stop\ndata: {"contentBlockIndex": 0}\n\n',
            'event: message_stop\ndata: {"stopReason": "end_turn"}\n\n',
            error_event.to_sse_format(),
        ]

    @staticmethod
    def _new_call_slot(call_index: int) -> Dict[str, Any]:
        """A ``per_message_metadata`` entry for one model call.

        ``call_index`` is the call's position plus the retries so far: the
        hooks that key per-call data by model call (prefix fingerprints, tool
        census, context ledger) count every BeforeModelCallEvent, retried
        attempts included.
        """
        return {
            "usage": {},
            "metrics": {},
            "start_time": time.time(),  # When this message started
            "first_token_time": None,  # When first token was received
            "end_time": None,  # When this message ended
            "call_index": call_index,
            # Lengths of what the call streamed, for `outputChars`.
            "text_chars": 0,
            "reasoning_chars": 0,
            "reasoning_signature_chars": 0,
        }

    @staticmethod
    def _count_reasoning(slot: Dict[str, Any], data: Any) -> None:
        """Add one reasoning event's lengths to its call slot. Lengths only."""
        if not isinstance(data, dict):
            return
        text = data.get("reasoningText")
        if isinstance(text, str):
            slot["reasoning_chars"] = slot.get("reasoning_chars", 0) + len(text)
        signature = data.get("reasoning_signature")
        if isinstance(signature, str):
            slot["reasoning_signature_chars"] = slot.get("reasoning_signature_chars", 0) + len(signature)

    @staticmethod
    def _output_chars(slot: Any) -> Optional[Dict[str, int]]:
        """``outputChars`` for a call's cost row, or ``None`` when it streamed
        nothing measurable or the cost diagnostics are off.

        ``text`` is the answer the call streamed and ``reasoning`` the thinking
        it streamed. ``reasoningSignature`` is the length of the reasoning
        block's signature: with summarized thinking the streamed text is a
        short summary while the signature carries the full thinking, so its
        length is what tracks the reasoning share of the billed output tokens
        (see ``REASONING_SIGNATURE_CHARS_PER_TOKEN`` in the compaction policy).
        What the model wrote to call tools is the census's ``inputChars``.
        """
        if not isinstance(slot, dict) or not cost_diagnostics_enabled():
            return None
        chars = {
            "text": slot.get("text_chars", 0),
            "reasoning": slot.get("reasoning_chars", 0),
            "reasoningSignature": slot.get("reasoning_signature_chars", 0),
        }
        chars = {name: count for name, count in chars.items() if isinstance(count, int) and count > 0}
        return chars or None

    @staticmethod
    def _last_persisted_role(agent: Any) -> Optional[str]:
        """Role of the message at the tail of ``agent.messages``, or ``None``.

        Strands' ``MessageAddedEvent``/``append_message`` hook persists each
        completed message to AgentCore Memory as it lands, so the live
        ``agent.messages`` list mirrors the persisted session tail. The
        synthetic-error persistence paths pass this to
        ``persist_synthetic_messages`` so it can drop a write that would create
        two consecutive same-role turns (the corruption that bricks a session
        under Bedrock's strict alternation rule). Reads the in-memory list
        rather than round-tripping AgentCore Memory — the same 80-250ms query
        the coordinator deliberately avoids elsewhere. Best-effort: any failure
        returns ``None`` so the caller persists verbatim (prior behavior).
        """
        try:
            messages = getattr(agent, "messages", None) or []
            if messages:
                return messages[-1].get("role")
        except Exception:  # noqa: BLE001 - guard is best-effort
            logger.debug("Could not read agent.messages tail for alternation guard", exc_info=True)
        return None

    @staticmethod
    def _append_interrupted_reply(
        agent: Any,
        session_id: str,
        message: str,
        *,
        tail: Optional[Dict[str, Any]],
        history_len: int,
    ) -> bool:
        """Give the live conversation the synthetic reply Memory just got.

        ``persist_synthetic_messages`` writes straight to Memory and nothing
        appends it to ``agent.messages``. The next turn usually hits the agent
        cache, where ``initialize()`` never re-runs, so without this the model
        answers the follow-up from ``[question, follow-up]`` with no partial,
        while a later restore from Memory produces a different history and
        re-writes the cached prefix. Same class as #741 and #751.

        Appends **in place**: the list is aliased across every agent serving
        this ``(session, user)`` (``_adopt_session_conversation``), so one
        append reaches all of them and nothing is held on this instance. The
        message is the exact dict ``persist_synthetic_messages`` stores, so a
        later restore serializes it byte for byte the same.

        Skipped when the list moved since the alternation decision was made
        (a new turn already appended its prompt): appending now would land the
        reply after the wrong user turn. Returns whether it appended.
        """
        try:
            messages = getattr(agent, "messages", None)
            if not isinstance(messages, list):
                return False
            if len(messages) != history_len or (messages[-1] if messages else None) is not tail:
                logger.warning(
                    "Session %s: conversation moved before the interrupted reply "
                    "could join it in process; Memory holds it, this process does not",
                    session_id,
                )
                return False
            messages.append({"role": "assistant", "content": [{"text": message}]})
            return True
        except Exception:  # noqa: BLE001 - best-effort, like the rest of the teardown
            logger.error(
                "Failed to append interrupted reply to the live conversation for session %s",
                session_id, exc_info=True,
            )
            return False

    @staticmethod
    def _drop_unpersisted_tail(agent: Any, session_manager: Any, session_id: str) -> int:
        """Take back out of ``agent.messages`` what Memory refused after the cancel.

        A Stop sets ``session_manager.cancelled`` and the turn's
        ``cancel_signal`` together. Strands checks the signal before each
        model chunk, so a cut generation ends inside Strands: it appends its
        own ``"Cancelled by user"`` assistant message (and a cancelled tool
        batch its tool results) before any event reaches the stop check in
        ``stream_response``. ``append_message`` refuses each one because the
        turn is cancelled, so they sit in the live list and nowhere else.

        Left there, the alternation decision below reads an assistant tail
        that Memory does not have and persists nothing: the partial is lost,
        Memory ends on the user turn, and the next turn stores user → user
        under an ``<interruption_note>`` pointing at a partial that is not
        there. The next model call on the cached agent would also be sent
        Strands' stand-in, which no restore reproduces.

        Pops, in place (the list is aliased across agents), only messages at
        the tail that are the very objects refused, so nothing Memory holds is
        touched. Returns how many it removed.
        """
        take_refused = getattr(session_manager, "take_unpersisted_while_cancelled", None)
        if not callable(take_refused):
            return 0
        try:
            refused = take_refused()
            messages = getattr(agent, "messages", None)
            if not refused or not isinstance(messages, list):
                return 0
            removed = 0
            while messages and any(messages[-1] is message for message in refused):
                messages.pop()
                removed += 1
            if removed:
                logger.info(
                    "Session %s: took %d message(s) Memory refused after the cancel "
                    "out of the live conversation",
                    session_id, removed,
                )
            return removed
        except Exception:  # noqa: BLE001 - best-effort, like the rest of the teardown
            logger.error(
                "Could not reconcile the live conversation with Memory after a cancel for session %s",
                session_id, exc_info=True,
            )
            return 0

    async def _persist_interruption(
        self,
        agent: Any,
        session_id: str,
        user_id: str,
        partial_text: str,
        main_agent_wrapper: Any = None,
        accumulated_metadata: Optional[Dict[str, Any]] = None,
        initial_message_count: int = 0,
        current_assistant_message_index: int = -1,
        history_count: Optional[HistoryCount] = None,
        stream_start_time: Optional[float] = None,
        first_token_time: Optional[float] = None,
        reason: str = "connection_lost",
        per_message_metadata: Optional[List[Dict[str, Any]]] = None,
        turn_started_at: Optional[float] = None,
        citations: Optional[List] = None,
        turn_agent_id: Optional[str] = None,
        turn_project_id: Optional[str] = None,
        turn_attachment_plan: Optional[Dict[str, Any]] = None,
        turn_pasted_chars: Optional[int] = None,
        meter_usage: bool = True,
        model_retries: int = 0,
        original_message: Optional[str] = None,
        archive_appended_count: Optional[int] = None,
        session_manager: Any = None,
    ) -> None:
        """Persist the in-flight partial assistant turn + an interrupted
        marker when a turn is torn down mid-stream, meter the model calls
        the turn made, and archive what was persisted.

        ``reason`` records why: the default ``connection_lost`` is the
        disconnect backstop (conditional, never downgrades a stronger
        ``user_stopped`` the client beacon may have written); the cooperative
        Stop arm passes ``user_stopped`` so the marker is correct even if that
        beacon never landed.

        Runs from inside the ``except (CancelledError, GeneratorExit)`` arm,
        i.e. while the request task is being torn down. Any bare ``await``
        here would itself be cancelled before it completes, so the work is
        wrapped in ``asyncio.shield`` around an independent task — the writes
        finish even as the outer stream unwinds. Best-effort throughout: a
        failure logs and never masks the original teardown exception (the
        caller re-raises it).

        Only the assistant partial is persisted — the user turn (and any
        mid-turn message that completed before the interruption) was already
        committed by Strands' MessageAddedEvent/append_message hook (same
        reasoning as the error paths; canonical reference in
        ``session/persistence.py``).

        Role-alternation repair: a synthetic assistant turn is persisted only
        when it keeps user/assistant alternation valid — i.e. the last
        committed message is NOT itself an assistant turn. This covers two
        cases at once:
          * empty partial + dangling user tail → persist a minimal placeholder
            so the orphan user turn is answered (the user→user repair);
          * non-empty partial + assistant tail (an interrupted continuation/
            resume, where the tail is the message being extended) → SKIP, so we
            don't append a second consecutive assistant turn and brick the
            session. The partial stays a live-only affordance for that turn.
        Whenever nothing is persisted, only the marker is set. The write itself
        also passes ``last_persisted_role`` to ``persist_synthetic_messages`` so
        the centralized alternation guard is the single enforcement point.
        Whatever Memory gets, the live conversation gets too
        (``_append_interrupted_reply``), so the next turn's model sees the
        partial and the in-process history matches what a restore would build.

        ``history_count``, when passed, supersedes ``initial_message_count``
        and is resolved inside the shielded task, so the teardown cannot
        cancel the wait for it.

        ``meter_usage`` is False when another path already took this turn's
        usage (``turn_usage_recorded`` in ``stream_response``): a disconnect
        that lands while the success block or a failure arm is writing must
        not meter the same calls again.

        ``archive_appended_count`` is how many messages this request appended
        to ``agent.messages`` (``appended_since``); None skips the archive,
        which is what the caller passes when the success block already
        scheduled it or the turn cannot be placed. The interrupted turn is
        archived as Memory now holds it: the user's words, every assistant
        message that completed, and the partial when it was persisted (never
        the "interrupted before any content" placeholder), so a stopped turn
        is searchable and survives Memory expiry like any other
        (docs/specs/conversation-search.md §4).

        ``session_manager`` is the turn's own (it defaults to the wrapper's):
        whatever it refused to persist after the cancel is first taken back
        out of the live list (``_drop_unpersisted_tail``), so every decision
        below reads the tail Memory actually holds.
        """
        turn_session_manager = (
            session_manager
            if session_manager is not None
            else getattr(main_agent_wrapper, "session_manager", None)
        )
        # Synchronous, before anything can yield: the live list must mirror
        # Memory before the alternation decision, the in-flight estimate
        # (keyed to the request's message count) and the archive read it.
        refused_removed = self._drop_unpersisted_tail(agent, turn_session_manager, session_id)

        async def _do() -> None:
            base_index = initial_message_count
            if history_count is not None:
                base_index = await history_count.resolve()
            text = partial_text.strip()
            last_role = None
            tail = None
            history_len = 0
            archive_messages: List[Dict[str, Any]] = []
            try:
                messages = getattr(agent, "messages", None) or []
                if messages:
                    tail = messages[-1]
                    last_role = tail.get("role")
                history_len = len(messages)
                if archive_appended_count is not None:
                    archive_messages = list(messages)
            except Exception:  # noqa: BLE001 - diagnostic only
                logger.debug("Could not read agent.messages tail", exc_info=True)

            message = text if text else "[Response interrupted before any content was generated]"
            # Persist the synthetic assistant turn only when it preserves
            # alternation: never when the tail is already an assistant turn
            # (an interrupted continuation/resume — appending here would create
            # consecutive assistant turns and brick the session). Otherwise a
            # non-empty partial is worth persisting, and an empty partial is
            # persisted only to answer a dangling user turn.
            should_persist = (bool(text) or last_role == "user") and last_role != "assistant"
            partial_persisted = False
            if should_persist:
                try:
                    from agents.main_agent.session.persistence import persist_synthetic_messages
                    from agents.main_agent.session.session_factory import SessionFactory

                    persist_session_manager = SessionFactory.create_session_manager(
                        session_id=session_id,
                        user_id=user_id,
                        caching_enabled=False,
                        memory_extraction=_memory_extraction_of(main_agent_wrapper),
                    )
                    partial_persisted = persist_synthetic_messages(
                        persist_session_manager,
                        session_id,
                        [("assistant", message)],
                        last_persisted_role=last_role,
                    )
                except Exception as persist_error:
                    logger.error(
                        "Failed to persist interrupted partial for session %s: %s",
                        session_id, persist_error, exc_info=True,
                    )
            else:
                logger.info(
                    "Interruption for session %s — marker only, no synthetic write "
                    "(in-flight partial present=%s, history tail role=%s)",
                    session_id, bool(text), last_role,
                )

            # Archive after the persist, so the object mirrors what Memory
            # holds. A background write, like the success path's; this whole
            # task already runs after the stream was cut.
            if archive_appended_count is not None:
                try:
                    from apis.shared.conversation_archive.live import schedule_turn_archive

                    # The caller counted before the refused tail came out.
                    appended = max(0, archive_appended_count - refused_removed)
                    if partial_persisted and text:
                        archive_messages.append({"role": "assistant", "content": [{"text": text}]})
                        appended += 1
                    schedule_turn_archive(
                        messages=archive_messages,
                        user_id=user_id,
                        session_id=session_id,
                        turn_first_index=base_index,
                        appended_count=appended,
                        original_message=original_message,
                        project_id=turn_project_id,
                        assistant_id=turn_agent_id,
                    )
                except Exception as archive_error:  # noqa: BLE001
                    logger.error(
                        "Failed to schedule archive of interrupted turn for session %s: %s",
                        session_id, archive_error, exc_info=True,
                    )

            try:
                from apis.shared.sessions.metadata import set_interrupted_turn

                await set_interrupted_turn(
                    session_id, user_id, reason=reason, source="cancellation"
                )
            except Exception as marker_error:
                logger.error(
                    "Failed to persist interrupted_turn marker for session %s: %s",
                    session_id, marker_error, exc_info=True,
                )

            # Interrupted-turn metering. A Stop or disconnect skips the
            # post-loop block, so without this the calls the turn already
            # completed — billed by the provider — reach no cost row, no
            # session aggregate and no quota. On a Stop the client's socket is
            # also gone, so the `done`-path metadata SSE never reached it and
            # these rows are what hydrate the per-message and session cost
            # badges on reload.
            #
            # Every call that reported usage is metered, keyed to the
            # odd-position message id the success path uses — whatever the
            # tail looks like, so a Stop during tool execution (assistant
            # tail, nothing synthetic persisted) still meters the calls
            # before it.
            #
            # The call in flight is the one the synthetic reply above stands
            # in for: it exists exactly when that reply was persisted (the
            # tail is the turn's user or tool-result message, so a model call
            # was streaming or awaiting its first token). A cut generation
            # often never delivered the provider's terminal usage event, so
            # its whole usage is estimated — prompt size, the tokens of the
            # partial we streamed, and the cache bucket the prompt belongs in
            # — and the row says so (`interrupted_usage`). Never estimated for
            # a Stop during tool execution: the projection then describes the
            # last completed call, which is already metered.
            if meter_usage and main_agent_wrapper is not None:
                try:
                    await self._update_session_metadata(
                        session_id=session_id,
                        user_id=user_id,
                        message_id=None,
                        agent=main_agent_wrapper,
                    )

                    slots = [dict(meta) for meta in (per_message_metadata or [])]
                    metered = [idx for idx, meta in enumerate(slots) if meta.get("usage")]
                    in_flight_idx: Optional[int] = None
                    if should_persist:
                        # An open slot (message_start seen, no message_stop)
                        # is the call in flight; otherwise it is the next one,
                        # which had not streamed anything yet.
                        open_slot = bool(slots) and slots[-1].get("end_time") is None
                        in_flight_idx = (
                            current_assistant_message_index
                            if open_slot
                            else current_assistant_message_index + 1
                        )
                        if in_flight_idx not in metered:
                            estimated = await self._interrupted_call_usage(
                                strands_agent=agent,
                                wrapper=main_agent_wrapper,
                                partial_text=text,
                            )
                            if estimated:
                                while len(slots) <= in_flight_idx:
                                    # Its hooks' index counts this turn's
                                    # retried attempts, like any slot's.
                                    slots.append(
                                        {"usage": {}, "metrics": {}, "call_index": len(slots) + model_retries}
                                    )
                                slots[in_flight_idx] = {**slots[in_flight_idx], **estimated}
                                metered.append(in_flight_idx)

                    if metered:
                        await self._store_turn_call_metadata(
                            session_id=session_id,
                            user_id=user_id,
                            main_agent_wrapper=main_agent_wrapper,
                            calls=[(idx, base_index + 2 * idx + 1) for idx in metered],
                            per_message_metadata=slots,
                            accumulated_metadata=accumulated_metadata or {"usage": {}, "metrics": {}},
                            stream_start_time=stream_start_time if stream_start_time is not None else time.time(),
                            stream_end_time=time.time(),
                            first_token_time=first_token_time,
                            turn_started_at=turn_started_at,
                            citations=citations,
                            turn_agent_id=turn_agent_id,
                            turn_project_id=turn_project_id,
                            turn_attachment_plan=turn_attachment_plan,
                            turn_pasted_chars=turn_pasted_chars,
                            # The breakdown describes the call in flight, so
                            # only a row for that call may carry it.
                            attach_context_breakdown=metered[-1] == in_flight_idx,
                            # A Stop the coordinator saw is `stopped`; a turn
                            # torn down by the connection closing is
                            # `interrupted` (that includes a Stop whose signal
                            # lost the race with the disconnect).
                            outcome="stopped" if reason == "user_stopped" else "interrupted",
                        )
                    logger.info(
                        "📊 Metered interrupted turn for session %s: %d model call(s) (in flight: %s)",
                        session_id, len(metered), in_flight_idx,
                    )
                except Exception as meta_error:
                    logger.error(
                        "Failed to persist interrupted-turn metadata for session %s: %s",
                        session_id, meta_error, exc_info=True,
                    )

            # Last, after metering: the in-flight estimate describes the
            # request the cut call sent, and its native count is keyed to that
            # request's message count (``get_projected_input_tokens``). With
            # the reply appended first the count no longer matched, a first
            # turn had no fallback, and the stopped call went unmetered.
            if partial_persisted:
                self._append_interrupted_reply(
                    agent, session_id, message, tail=tail, history_len=history_len
                )

        try:
            await asyncio.shield(asyncio.ensure_future(_do()))
        except asyncio.CancelledError:
            # The shield itself was cancelled from outside while _do() ran —
            # the inner task keeps running to completion (that's the point of
            # shield). Swallow here and let the caller re-raise the original.
            logger.debug("interrupted-turn persistence shield cancelled; inner write continues")

    async def _interrupted_call_usage(
        self,
        *,
        strands_agent: Any,
        wrapper: Any,
        partial_text: str,
    ) -> Optional[Dict[str, Any]]:
        """Estimated usage for the model call this interruption cut off.

        A cut generation frequently never delivers Bedrock's terminal usage
        event, so ``accumulated_metadata['usage']`` is empty and the call
        would reach the cost row with nothing on it. Everything that can be
        established about what it consumed — the projected prompt size, the
        tokens of the answer we streamed, and which billing bucket the prompt
        belongs in — is assembled in
        :mod:`agents.main_agent.streaming.interrupted_usage`, which also
        records the method behind each figure so the row never presents an
        estimate as a measurement.

        Returns the slot payload to merge (``usage`` + ``usageEstimate``), or
        ``None`` when the input size cannot be established — there is no
        honest row to write then. Runs inside the shielded teardown task,
        after the stream is over; never on the path to a first token.
        """
        try:
            from agents.main_agent.streaming.interrupted_usage import (
                build_interrupted_call_usage,
            )

            return await build_interrupted_call_usage(
                strands_agent=strands_agent,
                wrapper=wrapper,
                partial_text=partial_text,
            )
        except Exception:  # noqa: BLE001 - best-effort enrichment only
            logger.debug("Could not estimate interrupted-turn usage", exc_info=True)
            return None

    async def _persist_paused_turn_snapshot(
        self,
        agent: Any,
        session_id: Optional[str],
        user_id: Optional[str],
        main_agent_wrapper: Any,
        invocation_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist a ``PausedTurnSnapshot`` capturing the agent's construction
        params so a resume after refresh / cache eviction rebuilds the same
        agent shape (matching tool registry) and lets Strands restore
        ``_interrupt_state`` from AgentCore Memory.

        Called once per pause from the ``done`` branch — shared across
        interrupt extractors so any flavor of pause (OAuth consent, tool
        approval, future variants) gets a snapshot. Multiple interrupts in
        the same turn share one snapshot; they were all built against the
        same agent. The resume window is ``paused_turn_ttl``: an hour for an
        attended turn, a week for a headless run, whose owner was not watching
        when it paused. A too-late resume streams a conversational refusal
        (``ResumeUnavailable`` in the chat route), never an HTTP error.

        Persistence is best-effort: a DynamoDB write failure logs but does
        not break the live SSE flow.
        """
        from apis.shared.sessions.metadata import set_paused_turn
        from apis.shared.sessions.models import PausedTurnSnapshot, paused_turn_ttl

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return
        if not (session_id and user_id):
            return
        snapshot_source = (
            getattr(main_agent_wrapper, "_construction_snapshot", None)
            if main_agent_wrapper
            else None
        )
        if not snapshot_source:
            return

        # The unattended run this turn belongs to (proactive-trust §7.2), from the
        # request's own state, never the agent's: a cached agent serves many runs.
        from agents.main_agent.core.action_audit import run_from_state

        unattended = run_from_state(invocation_state)
        try:
            now = datetime.now(timezone.utc)
            inference_params = snapshot_source.get("inference_params") or {}
            snapshot = PausedTurnSnapshot(
                enabled_tools=snapshot_source.get("enabled_tools"),
                model_id=snapshot_source.get("model_id"),
                provider=snapshot_source.get("provider"),
                temperature=inference_params.get("temperature"),
                system_prompt=snapshot_source.get("system_prompt"),
                caching_enabled=snapshot_source.get("caching_enabled"),
                max_tokens=inference_params.get("max_tokens"),
                agent_type=snapshot_source.get("agent_type"),
                client_surface=snapshot_source.get("client_surface"),
                client_tools=snapshot_source.get("client_tools"),
                enabled_skills=snapshot_source.get("enabled_skills"),
                inference_params=dict(inference_params) if inference_params else None,
                mantle_api_mode=snapshot_source.get("mantle_api_mode"),
                mantle_region=snapshot_source.get("mantle_region"),
                assistant_id=snapshot_source.get("assistant_id"),
                memory_binding=snapshot_source.get("memory_binding"),
                memory_mode=snapshot_source.get("memory_mode"),
                memory_context=snapshot_source.get("memory_context"),
                text_only_model=snapshot_source.get("text_only_model"),
                run_mode=snapshot_source.get("run_mode"),
                project_id=snapshot_source.get("project_id"),
                run_id=unattended.run_id if unattended else None,
                run_trigger=unattended.trigger if unattended else None,
                run_schedule_id=unattended.schedule_id if unattended else None,
                act_without_asking=list(unattended.act_without_asking) if unattended and unattended.act_without_asking else None,
                captured_at=now.isoformat(),
                expires_at=(now + paused_turn_ttl(session_id)).isoformat(),
            )
            await set_paused_turn(session_id, user_id, snapshot)
        except Exception as e:
            logger.error(
                "Failed to persist paused_turn snapshot for session %s: %s",
                session_id, e, exc_info=True,
            )

    def _extract_preflight_consent_events(
        self,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield an `oauth_required` event per OAuth-gated MCP tool that was
        dropped at agent-build time because the user hasn't consented.

        These are NOT Strands interrupts — the turn ran to completion, just
        without the tool, because an unauthorized `tools/list` meant we never
        learned what the server exposes and so could never advertise it to
        the model. The events therefore carry no `interruptId` and the
        frontend must not try to resume anything; it shows the Connect
        affordance, and the tool registers by itself on the next turn once
        `_recover_oauth_preflight` can warm a real token from the vault.

        Deliberately not persisted as a `pending_interrupt` breadcrumb: those
        are keyed by interrupt id for the resume path, and a refresh doesn't
        need one here — while consent is still outstanding, the next turn
        fails pre-flight again and re-emits this event.
        """
        if not user_id:
            return []

        from agents.main_agent.integrations.external_mcp_client import (
            get_external_mcp_integration,
        )
        from apis.shared.oauth.models import OAuthRequiredEvent

        try:
            pending = get_external_mcp_integration().take_pending_consents(user_id)
        except Exception:
            logger.exception("Failed to read pre-flight OAuth consents")
            return []

        events: List[str] = []
        for provider_id, authorization_url in sorted(pending.items()):
            logger.info(
                "Emitting pre-flight oauth_required for provider=%s", provider_id
            )
            events.append(
                OAuthRequiredEvent(
                    provider_id=provider_id,
                    authorization_url=authorization_url,
                ).to_sse_format()
            )
        return events

    async def _extract_oauth_required_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
        triggering_message_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `oauth_required` event per pending OAuth
        interrupt on the agent, persisting each one to session metadata so
        the frontend can rediscover them after a refresh.

        The Strands `_interrupt_state` is populated when `OAuthConsentHook`
        calls `event.interrupt(...)`. We look for interrupts whose `reason`
        carries `type: "oauth_required"` and translate them into the SSE
        shape the frontend already understands. Non-OAuth interrupts (other
        approval gates added later) are ignored here so they can be handled
        by their own SSE event types.

        The ``PausedTurnSnapshot`` is written separately by
        :meth:`_persist_paused_turn_snapshot` on the same ``done`` event —
        any pause flavor needs the snapshot, so it's hoisted out of here.

        Persistence is best-effort: a DynamoDB write failure logs but does
        not break the live SSE flow.
        """
        from apis.shared.oauth.models import OAuthRequiredEvent
        from apis.shared.sessions.metadata import add_pending_interrupt
        from apis.shared.sessions.models import PendingInterrupt

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != "oauth_required":
                continue
            provider_id = reason.get("providerId")
            authorization_url = reason.get("authorizationUrl")
            if not provider_id or not authorization_url:
                logger.warning(
                    "OAuth interrupt missing providerId or authorizationUrl: id=%s",
                    interrupt.id,
                )
                continue

            # Persist the breadcrumb before yielding so a client that loads
            # the session a moment later sees this interrupt. Only attempt
            # when we have session/user context — preview/anonymous flows
            # don't have a metadata record to write to.
            if session_id and user_id:
                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            provider_id=provider_id,
                            triggering_message_id=triggering_message_id,
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            events.append(
                OAuthRequiredEvent(
                    provider_id=provider_id,
                    authorization_url=authorization_url,
                    interrupt_id=interrupt.id,
                ).to_sse_format()
            )
        return events

    async def _extract_tool_approval_required_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `tool_approval_required` event per pending
        per-tool approval interrupt on the agent, persisting each one to
        session metadata so the frontend can rediscover them after a refresh.

        The ``PausedTurnSnapshot`` needed to rebuild the agent on resume is
        written by :meth:`_persist_paused_turn_snapshot` on the same
        ``done`` event — independent of which interrupt flavor caused the
        pause.

        Persistence is best-effort: a DynamoDB write failure logs but does
        not break the live SSE flow.
        """
        from apis.shared.sessions.metadata import add_pending_interrupt
        from apis.shared.sessions.models import PendingInterrupt
        from apis.shared.tool_approval.models import ToolApprovalRequiredEvent

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != "tool_approval_required":
                continue
            tool_name = reason.get("toolName")
            if not tool_name:
                logger.warning(
                    "Tool approval interrupt missing toolName: id=%s", interrupt.id
                )
                continue

            tool_use_id = reason.get("toolUseId", "")
            tool_input = reason.get("toolInput")
            message = reason.get("message", "")

            # Persist the breadcrumb before yielding so a client that
            # refreshes mid-prompt can rehydrate the approve/decline UI.
            # Only attempt when we have session/user context — preview /
            # anonymous flows have no metadata record to write to.
            if session_id and user_id:
                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            kind="tool_approval",
                            tool_use_id=tool_use_id,
                            tool_name=tool_name,
                            tool_input=tool_input,
                            message=message,
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist tool_approval pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            events.append(
                ToolApprovalRequiredEvent(
                    interrupt_id=interrupt.id,
                    tool_use_id=tool_use_id,
                    tool_name=tool_name,
                    tool_input=tool_input,
                    message=message,
                ).to_sse_format()
            )
        return events

    async def _extract_user_question_required_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `user_question_required` event per pending
        ``ask_user_question`` interrupt, persisting each one so the picker
        rehydrates after a refresh.

        Structurally identical to
        :meth:`_extract_tool_approval_required_events` — the difference is only
        where the interrupt came from. That one is raised by a hook before
        someone else's tool; this one is raised by the ``ask_user_question``
        tool itself through ``ToolContext``. Strands routes both through
        ``_stop_for_interrupts``, so by the time we read
        ``agent._interrupt_state`` the two are indistinguishable and the
        ``PausedTurnSnapshot`` written on this same ``done`` event covers both.

        Persistence is best-effort: a DynamoDB write failure logs but does not
        break the live SSE flow — the user still sees the prompt, they just
        lose it on a refresh.
        """
        from apis.shared.sessions.metadata import add_pending_interrupt
        from apis.shared.sessions.models import PendingInterrupt
        from apis.shared.user_questions.models import (
            UserQuestion,
            UserQuestionRequiredEvent,
            encode_questions,
        )

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != "user_question_required":
                continue

            raw_questions = reason.get("questions") or []
            try:
                questions = [UserQuestion.model_validate(q) for q in raw_questions]
            except Exception as e:  # noqa: BLE001 - never break the stream
                logger.warning(
                    "User-question interrupt carries unrenderable questions "
                    "(id=%s): %s",
                    interrupt.id, e,
                )
                continue
            if not questions:
                logger.warning(
                    "User-question interrupt has no questions: id=%s", interrupt.id
                )
                continue

            tool_use_id = reason.get("toolUseId", "")

            # Persist the breadcrumb before yielding so a client that refreshes
            # mid-prompt can rehydrate the picker.
            if session_id and user_id:
                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            kind="user_question",
                            tool_use_id=tool_use_id,
                            tool_name="ask_user_question",
                            questions=encode_questions(questions),
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist user_question pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            events.append(
                UserQuestionRequiredEvent(
                    interrupt_id=interrupt.id,
                    tool_use_id=tool_use_id,
                    questions=questions,
                ).to_sse_format()
            )
        return events

    async def _extract_mcp_elicitation_required_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted ``mcp_elicitation_required`` event per form
        an MCP server is waiting on, persisting each one so the form rehydrates
        after a refresh (``docs/specs/mcp-elicitation.md`` §4).

        Raised by ``elicitation_middleware`` through
        ``ExecuteToolContext.interrupt``; Strands stops for it exactly as it
        does for a hook or tool interrupt, so the ``PausedTurnSnapshot`` on
        this same ``done`` event covers it. One difference from the other
        extractors: a call that elicits twice pauses twice, and the first
        round's interrupt is still in the state, answered. Only an unanswered
        one is a form to show.

        Persistence is best-effort, as for the other kinds.
        """
        from apis.shared.mcp_elicitation.forms import (
            ELICITATION_EVENT_TYPE,
            event_payload,
            event_sse,
        )
        from apis.shared.sessions.metadata import add_pending_interrupt
        from apis.shared.sessions.models import PendingInterrupt

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != ELICITATION_EVENT_TYPE:
                continue
            if interrupt.response is not None:
                continue
            if not reason.get("fields"):
                logger.warning("MCP elicitation interrupt has no fields: id=%s", interrupt.id)
                continue

            if session_id and user_id:
                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            kind="mcp_elicitation",
                            tool_use_id=reason.get("toolUseId") or None,
                            tool_name=reason.get("toolName") or None,
                            elicitation=json.dumps(event_payload(interrupt.id, reason)),
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist mcp_elicitation pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            events.append(event_sse(interrupt.id, reason))
        return events

    async def _extract_client_tool_call_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `client_tool_call` event per pending
        client-executed tool interrupt (``apis.shared.client_tools``).

        Same shape as :meth:`_extract_user_question_required_events`: the tool
        raised the interrupt itself through ``ToolContext``, and the client
        answers by resuming with an ``interrupt_responses`` entry. Only a client
        that declared ``client_tools`` on the request can receive one of these,
        since only such a turn has the tools to call.
        """
        from apis.shared.client_tools import ClientToolCallEvent, INTERRUPT_TYPE
        from apis.shared.sessions.metadata import add_pending_interrupt
        from apis.shared.sessions.models import PendingInterrupt

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != INTERRUPT_TYPE:
                continue
            tool_name = str(reason.get("toolName") or "")
            if not tool_name:
                logger.warning("client_tool_call interrupt has no toolName: id=%s", interrupt.id)
                continue
            tool_use_id = str(reason.get("toolUseId") or "")
            arguments = reason.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}

            if session_id and user_id:
                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            kind="client_tool",
                            tool_use_id=tool_use_id,
                            tool_name=tool_name,
                            tool_input=json.dumps(arguments, default=str),
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist client_tool pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            events.append(
                ClientToolCallEvent(
                    interrupt_id=interrupt.id,
                    tool_use_id=tool_use_id,
                    tool_name=tool_name,
                    arguments=arguments,
                ).to_sse_format()
            )
        return events

    async def _extract_browser_login_required_events(
        self,
        agent: Any,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `browser_login_required` event per pending
        ``request_user_login`` interrupt, and project the browser session onto
        the metadata row so app-api can mint a live view for it.

        Structurally the same as
        :meth:`_extract_user_question_required_events` — a tool-raised
        interrupt Strands routes through ``_stop_for_interrupts``, so the
        ``PausedTurnSnapshot`` written on this same ``done`` event covers it.

        Two things are specific to this flavor:

        * **The conversation id is added here, not in the tool.** The tool
          knows only which *browser* session it handed over;
          ``sessionId`` on the event means the conversation, as it does on
          every other SSE event, and this is the layer that has it.
        * **The D4 projection is written here too**, for the same reason: the
          write is keyed by conversation and owner, which the tool does not
          know. It is best-effort — without it the prompt still renders and
          the turn still resumes on skip; the user just has no working viewer.

        Nothing in either payload is a URL, and
        :func:`apis.shared.browser_takeover.assert_no_url` enforces that rather
        than trusting it.
        """
        from apis.shared.browser_takeover import (
            BrowserLoginRequiredEvent,
            BrowserSessionRef,
            assert_no_url,
            encode_ref,
        )
        from apis.shared.sessions.metadata import (
            add_pending_interrupt,
            set_browser_session,
        )
        from apis.shared.sessions.models import PendingInterrupt

        interrupt_state = getattr(agent, "_interrupt_state", None)
        if not interrupt_state or not getattr(interrupt_state, "activated", False):
            return []

        events: List[str] = []
        for interrupt in interrupt_state.interrupts.values():
            reason = interrupt.reason or {}
            if not isinstance(reason, dict) or reason.get("type") != "browser_login_required":
                continue

            try:
                ref = BrowserSessionRef.model_validate(reason)
            except Exception as e:  # noqa: BLE001 - never break the stream
                logger.warning(
                    "Browser-login interrupt carries an unusable session ref "
                    "(id=%s): %s",
                    interrupt.id, e,
                )
                continue

            tool_use_id = reason.get("toolUseId", "")
            prompt_reason = reason.get("reason")

            if session_id and user_id:
                try:
                    await set_browser_session(
                        session_id=session_id,
                        user_id=user_id,
                        ref=ref.model_dump(by_alias=True, exclude_none=True),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to project browser_session for %s: %s",
                        session_id, e, exc_info=True,
                    )

                try:
                    await add_pending_interrupt(
                        session_id=session_id,
                        user_id=user_id,
                        interrupt=PendingInterrupt(
                            interrupt_id=interrupt.id,
                            kind="browser_login",
                            tool_use_id=tool_use_id,
                            tool_name="request_user_login",
                            browser_session=encode_ref(ref),
                            reason=prompt_reason,
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                except Exception as e:
                    logger.error(
                        "Failed to persist browser_login pending_interrupt %s: %s",
                        interrupt.id, e, exc_info=True,
                    )

            event = BrowserLoginRequiredEvent(
                interrupt_id=interrupt.id,
                tool_use_id=tool_use_id,
                session_id=session_id or "",
                browser_session_id=ref.browser_session_id,
                browser_id=ref.browser_id,
                viewport=ref.viewport,
                deadline_at=ref.deadline_at,
                target_url=ref.target_url,
                reason=prompt_reason,
                # Only "is a viewer deployed": the mcp-sandbox origin ships
                # beside the viewer's own distribution, and is empty when it is
                # not deployed, in which case the SPA shows the prompt without
                # a viewer. The SPA never frames the viewer from this origin —
                # MCP Apps run there — and takes the viewer's own origin from
                # app-api's mint response, so the Runtime carries no new env.
                sandbox_origin=os.environ.get(
                    "AGENTCORE_MCP_APPS_SANDBOX_ORIGIN", ""
                ).strip(),
            )
            assert_no_url(event.model_dump(by_alias=True, exclude_none=True))
            events.append(event.to_sse_format())
        return events

    async def _extract_artifact_events(
        self,
        session_id: Optional[str],
        user_id: Optional[str],
        turn_start: datetime,
        produced_by_message_index: Optional[int] = None,
    ) -> List[str]:
        """Yield one SSE-formatted `artifact` event per artifact whose
        HEAD was created or updated during this turn.

        Identifies "this turn" by `updated_at >= turn_start` rather than
        parsing the tool result text: it reflects exactly what was
        persisted, handles multiple artifacts in one turn, and ignores
        artifacts carried over from earlier turns in the same session. A
        row with an unparseable `updated_at` is included (the artifact
        tool ran this turn and the SPA dedupes by id+version anyway).

        Best-effort: any failure (artifacts not configured for this env,
        DynamoDB error) logs and returns [] — never breaks the stream.
        """
        if not (session_id and user_id):
            return []
        try:
            from agents.builtin_tools.artifacts.service import (
                ArtifactConfigError,
                list_session_artifacts,
                set_produced_by_message_index,
            )

            rows = await asyncio.to_thread(
                list_session_artifacts, user_id, session_id
            )
        except ArtifactConfigError:
            return []
        except Exception as e:
            logger.warning("Failed to list session artifacts: %s", e)
            return []

        events: List[str] = []
        for row in rows:
            updated_at = row.get("updated_at") or ""
            try:
                touched = datetime.fromisoformat(updated_at) >= turn_start
            except (ValueError, TypeError):
                touched = True
            if not touched:
                continue
            artifact_id = row.get("artifact_id", "")
            version = int(row.get("version", 0))
            if produced_by_message_index is not None and artifact_id:
                try:
                    await asyncio.to_thread(
                        set_produced_by_message_index,
                        user_id,
                        artifact_id,
                        version,
                        produced_by_message_index,
                    )
                except Exception as e:  # noqa: BLE001 - best-effort linkage
                    logger.warning(
                        "Failed to stamp produced_by_message_index "
                        "(artifact=%s): %s",
                        artifact_id,
                        e,
                    )
            payload = {
                "type": "artifact",
                "artifactId": artifact_id,
                "version": version,
                "title": row.get("title", ""),
                "contentType": row.get(
                    "content_type", "text/html; charset=utf-8"
                ),
                "sessionId": session_id,
                "updatedAt": updated_at,
                "action": "created" if version == 1 else "updated",
                "producedByMessageIndex": produced_by_message_index,
            }
            events.append(
                f"event: artifact\ndata: {json.dumps(payload)}\n\n"
            )
        return events

    def _emit_ui_app_header_for_tool(
        self,
        tool_name: Optional[str],
        tool_use_id: Optional[str],
        emitted: set,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Emit a UI tool's instant header-only `ui_resource` shell (empty html).

        Runs at `content_block_start`, BEFORE the (potentially slow)
        `resources/read` in `_emit_ui_resource_for_tool`, so the App frame's
        header (icon + server + tool + shimmer) replaces the plain tool rail
        with no flash. Synchronous + cheap: it reads only the in-process
        catalog + captured `serverInfo` (no network). Deduped per toolUseId via
        its own `emitted` set so it never blocks the full html-bearing emit.
        Best-effort: any failure logs and returns [].
        """
        from agents.main_agent.integrations.mcp_apps import (
            build_ui_app_header,
            is_mcp_apps_host_enabled,
        )

        if not is_mcp_apps_host_enabled():
            return []
        if not tool_use_id or not tool_name or tool_use_id in emitted:
            return []
        try:
            payload = build_ui_app_header(tool_name, tool_use_id, user_id)
            if payload is None:
                return []
            emitted.add(tool_use_id)
            return [f"event: ui_resource\ndata: {json.dumps(payload)}\n\n"]
        except Exception as e:  # noqa: BLE001 - best-effort side channel
            logger.warning("Failed to emit ui_resource header: %s", e)
            return []

    async def _emit_ui_resource_for_tool(
        self,
        tool_name: Optional[str],
        tool_use_id: Optional[str],
        emitted: set,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Fetch, emit, and persist a tool's MCP App `ui_resource` (deduped).

        PR #3 of the MCP Apps host-renderer initiative
        (`docs/kaizen/scoping/mcp-apps-host-renderer.md`), generalised so the
        frame can mount EARLY. When the host flag is on and the tool declared
        a `ui://` resource in its `tools/list` `_meta.ui` (recorded in the
        catalog by PR #2), fetch that resource via the spec-mandated
        `resources/read` against the same MCP client that surfaced the tool,
        and emit a single

            `{type, toolUseId, resourceUri, html, mimeType, csp, permissions}`

        event with the HTML inlined (so the frontend needs no MCP client). The
        blocking `resources/read` runs in a worker thread so the live stream
        is not stalled.

        Two call sites share this via the `emitted` dedupe set: the early
        mount at a UI tool's `content_block_start` (so the App's bridge is
        live *before* arguments stream — the window the `ui_tool_input_partial`
        stream needs) and the legacy post-`tool_result` fallback (covers a
        tool whose name wasn't captured at block start). The resource shell is
        static per `resourceUri` — independent of the tool's args/result — so
        fetching it at block start yields the same payload as at result time.

        Inert and zero-cost when `AGENTCORE_MCP_APPS_HOST_ENABLED` is false.
        Best-effort: any failure logs and returns [] — never breaks the stream.
        """
        from agents.main_agent.integrations.mcp_apps import (
            fetch_ui_resource,
            is_mcp_apps_host_enabled,
        )

        if not is_mcp_apps_host_enabled():
            return []
        if not tool_use_id or tool_use_id in emitted or not tool_name:
            return []

        try:
            payload = await asyncio.to_thread(
                fetch_ui_resource, tool_name, tool_use_id, user_id
            )
            if payload is None:
                return []

            emitted.add(tool_use_id)

            # Persist for reload survival (best-effort). The `ui_resource`
            # event is inline and never re-streams, so without this the
            # `mcp-app-frame` falls back to a plain tool card after a refresh.
            # Mirrors how artifacts persist + stamp from this same coordinator;
            # the read side is the app-api messages endpoint's `uiResources`
            # sidecar. Inert when the sessions-metadata table is absent (dev).
            if session_id and user_id:
                try:
                    from apis.shared.mcp_apps.ui_resource_store import (
                        get_ui_resource_store,
                    )

                    await asyncio.to_thread(
                        get_ui_resource_store().store,
                        user_id=user_id,
                        session_id=session_id,
                        tool_use_id=tool_use_id,
                        resource_uri=payload.get("resourceUri", ""),
                        html=payload.get("html", ""),
                        mime_type=payload.get("mimeType", ""),
                        csp=payload.get("csp", {}),
                        permissions=payload.get("permissions", {}),
                        sandbox_origin=payload.get("sandboxOrigin", ""),
                        server_name=payload.get("serverName", ""),
                        icon=payload.get("icon", ""),
                        tool_name=payload.get("toolName", ""),
                    )
                except Exception:  # noqa: BLE001 - persistence is best-effort
                    logger.warning(
                        "Failed to persist ui_resource for reload "
                        "(toolUseId=%s)",
                        tool_use_id,
                        exc_info=True,
                    )

            return [f"event: ui_resource\ndata: {json.dumps(payload)}\n\n"]
        except Exception as e:  # noqa: BLE001 - best-effort side channel
            logger.warning("Failed to emit ui_resource event: %s", e)
            return []

    async def _extract_ui_resource_events(
        self,
        event: Dict[str, Any],
        tool_use_names: Dict[str, str],
        emitted: set,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Post-`tool_result` fallback emit of a tool's `ui_resource`.

        Pulls the toolUseId from the tool_result and delegates to
        `_emit_ui_resource_for_tool` (which dedupes against the early mount).
        """
        try:
            tool_result = event.get("data", {}).get("tool_result", {})
            if not isinstance(tool_result, dict):
                return []
            tool_use_id = tool_result.get("toolUseId") or tool_result.get(
                "tool_use_id"
            )
            tool_name = tool_use_names.get(tool_use_id) if tool_use_id else None
            return await self._emit_ui_resource_for_tool(
                tool_name,
                tool_use_id,
                emitted,
                session_id=session_id,
                user_id=user_id,
            )
        except Exception as e:  # noqa: BLE001 - best-effort side channel
            logger.warning("Failed to emit ui_resource event: %s", e)
            return []

    def _emit_tool_input_partial(
        self, tool_use_id: str, accumulated: str
    ) -> List[str]:
        """Emit a `ui_tool_input_partial` SSE from accumulated input fragments.

        Heals the streamed prefix of `toolUse.input` into the largest valid
        object it can (`heal_partial_json`) and ships it as the SEP-1865
        `tool-input-partial` payload, so an App that renders progressively
        (e.g. Excalidraw's guided camera tour) animates as the model generates
        the arguments. Skipped silently until the prefix heals to an object.
        Best-effort — never raises into the stream.
        """
        from apis.shared.mcp_apps.partial_json import heal_partial_json

        try:
            args = heal_partial_json(accumulated)
            if not args:
                return []
            payload = {
                "type": "ui_tool_input_partial",
                "toolUseId": tool_use_id,
                "arguments": args,
            }
            return [
                "event: ui_tool_input_partial\n"
                f"data: {json.dumps(payload)}\n\n"
            ]
        except Exception as e:  # noqa: BLE001 - best-effort side channel
            logger.warning("Failed to emit ui_tool_input_partial event: %s", e)
            return []

    def _arm_display_text(
        self,
        main_agent_wrapper: Any,
        *,
        session_id: str,
        user_id: str,
        message_index: int,
        display_text: Optional[str],
    ) -> None:
        """Prime this turn's ``displayText`` write on the agent's hook.

        No-op for a wrapper that carries no hook (voice, tests) — those fall
        through to the coordinator's end-of-turn backstop, which is exactly
        the behaviour they had before the hook existed.
        """
        hook = getattr(main_agent_wrapper, "display_text_hook", None)
        if hook is None:
            return
        try:
            hook.arm(
                session_id=session_id,
                user_id=user_id,
                message_index=message_index,
                display_text=display_text,
            )
        except Exception:  # noqa: BLE001 - never break a turn on a UI nicety
            logger.warning("Could not arm displayText hook", exc_info=True)

    def _display_text_written(self, main_agent_wrapper: Any) -> bool:
        """Whether the hook already stored this turn's ``displayText``.

        False whenever we can't tell, so the backstop runs — a duplicate put
        of an identical record is harmless, a missing one is the bug.
        """
        hook = getattr(main_agent_wrapper, "display_text_hook", None)
        if hook is None:
            return False
        try:
            return bool(hook.wrote_this_turn)
        except Exception:  # noqa: BLE001
            return False

    def _drain_steering_events(
        self, main_agent_wrapper: Any, session_id: str
    ) -> List[str]:
        """Emit one `steering_applied` SSE per confirmed mid-turn injection.

        Drained rather than pushed because the hook runs inside Strands' event
        loop, which has no route to the SSE stream. An entry appears here only
        once its carrying message is in history *and* its inbox entry is
        cleared — so the event is the client's signal that the follow-up is
        genuinely in the conversation and its queued composer entry can be
        dropped without risk of the text being sent twice.

        Best-effort: a wrapper without a steering hook (voice, tests) and any
        failure both yield nothing, leaving the entry queued for PR #916's
        end-of-turn flush.
        """
        hook = getattr(main_agent_wrapper, "steering_hook", None)
        if hook is None:
            return []
        try:
            applied = hook.drain_applied()
        except Exception:  # noqa: BLE001 - never break the stream on an ack
            logger.warning("Steering ack drain failed", exc_info=True)
            return []

        events = []
        for entry in applied:
            payload = {
                "type": "steering_applied",
                "sessionId": session_id,
                "entryId": entry.get("id"),
                "text": entry.get("text", ""),
            }
            events.append(
                f"event: steering_applied\ndata: {json.dumps(payload)}\n\n"
            )
        return events

    async def _merge_agent_status(
        self,
        events: AsyncGenerator[Dict[str, Any], None],
        main_agent_wrapper: Any,
        session_id: str,
        poll_side_frame: Optional[Callable[[], Optional[str]]] = None,
    ) -> AsyncGenerator[Any, None]:
        """Yield the agent's events, interleaved with status transitions as they happen.

        WHAT THIS FIXES
        ---------------
        ``_drain_agent_status_events`` is called from the coordinator's emit
        loop, which only regains control when the agent stream yields. During
        tool execution the agent stream yields NOTHING, so a ``tool_start`` sat
        in the hook's queue for exactly the silence it existed to explain and
        arrived bundled with its own ``tool_end``. Measured on a three-tool
        browse turn: the indicator read "Thinking" for all 4.5s and never named
        a tool. The SPA worked around it by deriving the running tool from the
        content stream instead — correct, but it leaves every OTHER phase
        (model call, batch shape) unreachable.

        HOW
        ---
        Race the agent stream's next event against a short timer. On a timeout,
        drain the hook and yield whatever it recorded; on an event, drain first
        (so a status still precedes the event it describes, exactly as before)
        and then yield the event.

        The in-flight ``__anext__`` is deliberately kept across timeouts rather
        than re-requested: an async generator cannot have two ``__anext__``
        calls outstanding, and re-creating it would drop events.

        ON EARLY EXIT
        -------------
        The coordinator abandons this stream on several paths (cooperative
        stop, max_tokens, a conversational error). Closing an async generator
        runs the ``finally`` below, which cancels the in-flight ``__anext__``.
        That throws ``CancelledError`` into ``process_agent_stream`` at its
        yield point and unwinds it — the cleanup-on-cancellation path that
        generator already documents and already took when the coordinator
        consumed it directly.

        ONE CONTEXT FOR EVERY STEP
        --------------------------
        Each ``__anext__`` runs as its own task, and a task runs in a *copy* of
        the context it was created from. Strands holds its spans open across
        yields (``use_span`` around the whole invocation, each cycle, each model
        stream), so a span attached in one step and detached in a later one
        tried to reset an OpenTelemetry token in a context that never saw it:
        ``Failed to detach context`` on every such exit (~5 per tool turn), and
        every span opened from the ambient context in between — the Memory
        ``CreateEvent`` calls, DynamoDB reads from hooks — parented to the
        request span instead of the cycle that caused it. Running every step in
        one ``Context`` restores what a plain ``async for`` gave the generator:
        one context that persists across its yields.

        Best-effort in both directions: with no hook (voice, tests) or a failing
        drain this degrades to a plain pass-through of the agent stream.
        """
        iterator = events.__aiter__()
        loop = asyncio.get_running_loop()
        stream_context = contextvars.copy_context()
        pending: Optional[asyncio.Future] = None
        try:
            while True:
                if pending is None:
                    pending = loop.create_task(
                        iterator.__anext__(), context=stream_context
                    )

                done, _ = await asyncio.wait({pending}, timeout=_STATUS_POLL_SECONDS)

                # On EVERY pass, including the ones where the agent stream
                # produced nothing — which is the entire point of this merge.
                for sse in self._drain_agent_status_events(
                    main_agent_wrapper, session_id
                ):
                    yield _StatusFrame(sse)
                side_frame = self._poll_side_frame(poll_side_frame)
                if side_frame:
                    yield _StatusFrame(side_frame)

                if not done:
                    continue

                completed, pending = pending, None
                try:
                    event = completed.result()
                except StopAsyncIteration:
                    # A transition recorded in the same instant the stream
                    # ended still belongs to this turn — most often the final
                    # `tool_end` of the last batch.
                    for sse in self._drain_agent_status_events(
                        main_agent_wrapper, session_id
                    ):
                        yield _StatusFrame(sse)
                    return

                yield event
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
                try:
                    await pending
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
                except Exception:  # noqa: BLE001 - the turn is already ending
                    logger.debug(
                        "Agent stream raised while cancelling the status merge",
                        exc_info=True,
                    )

    @staticmethod
    def _poll_side_frame(
        poll_side_frame: Optional[Callable[[], Optional[str]]],
    ) -> Optional[str]:
        """Best-effort: a failing poll must never break the stream it rides on."""
        if poll_side_frame is None:
            return None
        try:
            return poll_side_frame()
        except Exception:  # noqa: BLE001 - side-channel frames are never load-bearing
            logger.warning("Side-frame poll failed", exc_info=True)
            return None

    @staticmethod
    def _mark_first_model_output(turn_clock: Any, main_agent_wrapper: Any) -> None:
        """Close ``pre_model`` and ``model`` on the turn's clock.

        ``pre_model`` ends at the status hook's ``perf_counter`` stamp of this
        turn's first ``BeforeModelCallEvent``: the user message's append, LTM
        retrieval and the ``BeforeInvocation`` hooks sit before it, and
        ``ContextAttributionHook`` (registered ahead of the status hook). The
        hooks registered after it (census, ledger, fingerprint) and the
        model's own time to first token are ``model``. Without a stamp — a
        wrapper with no status hook — the two cannot be told apart and the
        whole gap is reported as ``pre_model_and_model``.
        """
        hook = getattr(main_agent_wrapper, "agent_status_hook", None)
        stamp = getattr(hook, "first_model_call_at", None)
        if stamp is None:
            _turn_clock_call(turn_clock, "mark", "pre_model_and_model")
            return
        _turn_clock_call(turn_clock, "mark_at", "pre_model", stamp)
        _turn_clock_call(turn_clock, "mark", "model")

    def _drain_agent_status_events(
        self, main_agent_wrapper: Any, session_id: str
    ) -> List[str]:
        """Emit one `agent_status` SSE per transition the status hook recorded.

        Drained rather than pushed for the same reason as steering: the hook
        runs inside Strands' event loop, which has no route to the SSE stream.
        Draining on every iteration of the emit loop keeps the transitions
        roughly interleaved with the content they describe — "thinking" lands
        before the text it precedes, "tool_start" before that tool's result.

        Best-effort: a wrapper without the hook (voice, tests) and any failure
        both yield nothing, leaving the SPA on its cycling phrases.
        """
        hook = getattr(main_agent_wrapper, "agent_status_hook", None)
        if hook is None:
            return []
        try:
            statuses = hook.drain_statuses()
        except Exception:  # noqa: BLE001 - never break the stream on narration
            logger.warning("Agent status drain failed", exc_info=True)
            return []

        events = []
        for status in statuses:
            payload = {"type": "agent_status", "sessionId": session_id, **status}
            events.append(f"event: agent_status\ndata: {json.dumps(payload)}\n\n")
        return events

    def _spawn_tool_summary_tasks(
        self,
        main_agent_wrapper: Any,
        session_id: str,
        user_id: str,
        tasks: List[Any],
        summarize: bool = True,
    ) -> None:
        """Kick off a Nova Micro summary for each tool batch that just closed.

        ``summarize=False`` (a quiet-watcher run) still drains the closed
        batches, so none is left for a later turn, and summarizes none.

        Concurrent with the agent stream, exactly like conversation-title
        generation: the batch is finished, so nothing downstream waits on this,
        and the agent's next model call is already in flight while Nova runs.

        Each task persists its own result before returning it, so reload
        survival does not depend on the emit loop still being alive when the
        summary lands — a turn that ends (or is cancelled) between the call and
        its completion still leaves the row behind for `GET /messages`.
        """
        hook = getattr(main_agent_wrapper, "agent_status_hook", None)
        if hook is None:
            return
        try:
            batches = hook.drain_batches()
        except Exception:  # noqa: BLE001
            logger.warning("Tool batch drain failed", exc_info=True)
            return
        if not batches:
            return

        from apis.shared.feature_flags import tool_summaries_enabled

        if not summarize or not tool_summaries_enabled():
            return

        for batch in batches:
            tasks.append(
                asyncio.create_task(
                    self._summarize_and_persist_batch(batch, session_id, user_id)
                )
            )

    @staticmethod
    async def _summarize_and_persist_batch(
        batch: Dict[str, Any], session_id: str, user_id: str
    ) -> Optional[Dict[str, Any]]:
        """Summarize one batch, persist it, and return the SSE payload.

        Returns None whenever there is nothing worth showing — the SPA keeps
        the deterministic formatter line it is already displaying, which is a
        good enough answer that no failure here is worth surfacing.
        """
        try:
            from apis.shared.tool_summaries import get_tool_summary_store
            from apis.shared.tool_summaries.summarizer import summarize_tool_batch

            summary = await summarize_tool_batch(
                batch.get("calls") or [], session_id=session_id, user_id=user_id
            )
            if not summary:
                return None

            batch_id = str(batch.get("batchId") or "")
            tool_use_ids = [str(t) for t in (batch.get("toolUseIds") or [])]

            # Deleted mid-turn (#1764): the delete cleanup has run, so a row
            # written now would outlive the conversation.
            from apis.shared.sessions.metadata import session_is_deleted

            if await session_is_deleted(session_id, user_id):
                logger.info("Session %s was deleted; tool batch summary not stored", session_id)
                return None

            # Persist before returning: the emit loop may never get to this
            # payload (cancelled turn, dropped connection), but the row is
            # what makes the summary survive a reload either way.
            await asyncio.to_thread(
                get_tool_summary_store().store,
                user_id=user_id,
                session_id=session_id,
                batch_id=batch_id,
                tool_use_ids=tool_use_ids,
                summary=summary,
            )
            return {
                "type": "tool_group_summary",
                "sessionId": session_id,
                "batchId": batch_id,
                "toolUseIds": tool_use_ids,
                "summary": summary,
            }
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a summary is never worth an error
            logger.debug("Tool batch summary task failed", exc_info=True)
            return None

    @staticmethod
    def _drain_handoff_suggestions(session_id: str, user_id: str) -> List[str]:
        """Harvest `suggest_handoff` chips into `handoff_suggested` SSEs (handoffs spec §4.4).

        The rows are already written by the tool, so this is the live view only. Keyed on
        `(user_id, session_id)`, because a chip carries the user's own conversation's words.
        Nothing is queued unless the tool ran, so a turn without it pays one dict lookup.
        """
        try:
            from apis.shared.handoff.suggestions import take_suggestions

            payloads = take_suggestions(user_id, session_id)
        except Exception:  # noqa: BLE001 - never worth breaking the stream
            logger.debug("handoff suggestion drain failed", exc_info=True)
            return []
        return [
            f"event: handoff_suggested\ndata: {json.dumps({'type': 'handoff_suggested', **payload})}\n\n"
            for payload in payloads
        ]

    @staticmethod
    async def _drain_source_provenance_events(session_id: str, user_id: str) -> List[str]:
        """Harvest `verify_sources` verdicts into `source_provenance` SSEs.

        The verdicts are already persisted by the tool, so this is purely the
        live view: nothing here is load-bearing for a reload, and a failure
        costs the user the mid-turn update and nothing else.

        Keyed on `(user_id, session_id)` because a session id alone does not
        name a conversation (CLAUDE.md) — two users on one session id must
        never drain each other's quoted document text.
        """
        from apis.shared.feature_flags import source_provenance_enabled

        if not source_provenance_enabled():
            return []
        try:
            from apis.shared.files.provenance_broker import take_provenance

            payloads = take_provenance(user_id, session_id)
        except Exception:  # noqa: BLE001 - never worth breaking the stream
            logger.debug("source provenance drain failed", exc_info=True)
            return []

        events: List[str] = []
        for payload in payloads:
            event = {
                "type": "source_provenance",
                "sessionId": session_id,
                "toolUseId": payload.get("toolUseId", ""),
                "claims": payload.get("claims") or [],
            }
            events.append(
                f"event: source_provenance\ndata: {json.dumps(event)}\n\n"
            )
        return events

    @staticmethod
    async def _drain_document_extractions(session_id: str, user_id: str) -> List[str]:
        """Harvest `document_extract` runs into `document_extraction` SSEs.

        The rows are already persisted by the tool, so this is purely the live
        view: nothing here is load-bearing for a reload, and a failure costs
        the user the mid-turn table and nothing else.

        Keyed on `(user_id, session_id)` because a session id alone does not
        name a conversation (CLAUDE.md) — two users on one session id must
        never drain each other's extracted document values.
        """
        from apis.shared.feature_flags import document_extract_enabled

        if not document_extract_enabled():
            return []
        try:
            from apis.shared.extraction.extraction_broker import take_extractions

            payloads = take_extractions(user_id, session_id)
        except Exception:  # noqa: BLE001 - never worth breaking the stream
            logger.debug("document extraction drain failed", exc_info=True)
            return []

        events: List[str] = []
        for payload in payloads:
            event = {"type": "document_extraction", "sessionId": session_id, **payload}
            events.append(
                f"event: document_extraction\ndata: {json.dumps(event)}\n\n"
            )
        return events

    @staticmethod
    async def _collect_tool_summary_events(
        tasks: List[Any], *, drain_all: bool = False, timeout: float = 3.0
    ) -> List[str]:
        """Harvest finished summary tasks into `tool_group_summary` SSEs.

        Non-blocking by default — only tasks that are already done are
        collected, so the agent stream is never held up waiting on Nova.

        `drain_all` is used once, just before the turn's final metadata and
        `done`: it waits up to `timeout` for stragglers so a summary that lands
        late still reaches the live view instead of only appearing on reload.
        A task that misses even that window is abandoned here but NOT
        cancelled — it has already persisted (or is about to), and the reload
        path will show it.
        """
        if not tasks:
            return []

        if drain_all:
            pending = [t for t in tasks if not t.done()]
            if pending:
                try:
                    await asyncio.wait(pending, timeout=timeout)
                except Exception:  # noqa: BLE001
                    pass

        events: List[str] = []
        still_running: List[Any] = []
        for task in tasks:
            if not task.done():
                still_running.append(task)
                continue
            try:
                payload = task.result()
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001
                logger.debug("Tool summary task raised", exc_info=True)
                continue
            if payload:
                events.append(
                    f"event: tool_group_summary\ndata: {json.dumps(payload)}\n\n"
                )
        tasks[:] = still_running
        return events

    def _format_sse_event(self, event: Dict[str, Any]) -> str:
        """
        Format processed event as SSE (Server-Sent Event)

        Args:
            event: Processed event from stream_processor {"type": str, "data": dict}

        Returns:
            str: SSE formatted event string with event type and data
        """
        try:
            event_type = event.get("type", "message")
            event_data = event.get("data", {})

            # Format as SSE with explicit event type
            return f"event: {event_type}\ndata: {json.dumps(event_data)}\n\n"
        except (TypeError, ValueError) as e:
            # Fallback for non-serializable objects (should never happen with new processor)
            logger.error(f"Failed to serialize event: {e}")
            return f"event: error\ndata: {json.dumps({'error': f'Serialization error: {str(e)}'})}\n\n"

    @staticmethod
    async def _resolve_window_and_line(main_agent_wrapper: Any) -> Tuple[Optional[int], Optional[int]]:
        """The serving model's context window and its long-context price line.

        Each is ``None`` when unknown; the line is the catalog's
        ``longContextThresholdTokens``, which most models do not have.

        Feeds the model-relative compaction policy, which cuts at
        ``window * COMPACTION_CEILING_RATIO`` — so a wrong value here does not
        mis-render a badge, it compacts early. The catalog is the source of
        truth; Strands' table is consulted only when the record carries no
        ``maxInputTokens``, and a disagreement between the two is logged for a
        human rather than resolved here (#267 — see
        ``apis/shared/models/context_window.py`` for why ours must win).

        Best-effort: a miss means the policy falls back to the fixed
        threshold, never an error.
        """
        model_config = getattr(main_agent_wrapper, "model_config", None)
        model_id = getattr(model_config, "model_id", None)
        if not model_id:
            return None, None
        try:
            from apis.shared.costs.pricing_config import get_model_by_model_id
            from apis.shared.models.context_window import resolve_context_window

            record = await get_model_by_model_id(model_id)
            value = getattr(record, "max_input_tokens", None) if record is not None else None
            window, _source = resolve_context_window(model_id, value)
            line = getattr(record, "long_context_threshold_tokens", None)
            return window, line if isinstance(line, int) and line > 0 else None
        except Exception as e:  # noqa: BLE001 - never let a lookup break the turn
            logger.debug(f"Skipping contextWindow lookup for compaction: {e}")
            return None, None

    @staticmethod
    async def _resolve_long_context(main_agent_wrapper: Any, session_manager: Any) -> Any:
        """This turn's long-context opt-in, or ``None`` when it cannot apply.

        For the model that served the turn (docs/specs/compaction-threshold-settings.md
        §3.11). Never before a first token: it can read the session row and the settings.
        """
        from apis.shared.feature_flags import compaction_settings_enabled

        model_id = getattr(getattr(main_agent_wrapper, "model_config", None), "model_id", None)
        if not model_id or not compaction_settings_enabled() or not hasattr(session_manager, "resolve_long_context"):
            return None
        from apis.shared.costs.pricing_config import get_model_by_model_id
        from apis.shared.models.long_context import long_context_window

        record, catalog_read = None, True
        try:
            record = await get_model_by_model_id(model_id)
        except Exception:  # noqa: BLE001 - an unread catalog is an answer here
            logger.warning("Model catalog unavailable; long-context opt-in unknown this turn")
            catalog_read = False
        return await session_manager.resolve_long_context(
            model_id,
            long_context_window(record),
            getattr(record, "long_context_threshold_tokens", None),
            catalog_read=catalog_read,
        )

    @staticmethod
    def _history_tokens_from_breakdown(agent: Any) -> Optional[int]:
        """The ``messages`` partition of this turn's context breakdown, or ``None``.

        Calibrates the compaction policy's per-message estimates against the
        measured size of the conversation portion of the prompt.
        """
        try:
            from agents.main_agent.session.hooks.context_attribution import get_context_breakdown

            breakdown = get_context_breakdown(agent)
            for partition in (breakdown or {}).get("partitions", []) or []:
                if isinstance(partition, dict) and partition.get("key") == "messages":
                    tokens = partition.get("tokens")
                    return int(tokens) if tokens is not None else None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Skipping history-token calibration: {e}")
        return None

    @staticmethod
    def _prefix_tokens_estimate(agent: Any) -> Optional[int]:
        """chars/4 of the agent's system prompt and tool specs, or ``None``.

        For compaction's fixed-prefix rule on a model with no measured split.
        Memoized on the agent under the spec count and system prompt length,
        so a cached agent serializes its tool specs once, not every turn.
        Runs after the turn's last call, never before a first token.
        """
        try:
            from agents.main_agent.session.compaction_policy import estimate_prefix_tokens

            system = getattr(agent, "_system_prompt_content", None) or getattr(agent, "system_prompt", None)
            specs = agent.tool_registry.get_all_tool_specs()
            key = (len(specs), len(json.dumps(system, default=str)) if system is not None else 0)
            memo = getattr(agent, "_compaction_prefix_estimate", None)
            if isinstance(memo, tuple) and len(memo) == 2 and memo[0] == key:
                return memo[1]
            value = estimate_prefix_tokens(system, specs)
            setattr(agent, "_compaction_prefix_estimate", (key, value))
            return value
        except Exception as e:  # noqa: BLE001 - compaction falls back to the window-only policy
            logger.debug(f"Skipping prefix estimate: {e}")
            return None

    def _log_cache_metrics(self, usage: Dict[str, Any], session_id: str) -> None:
        """
        Log cache performance metrics for monitoring and optimization.

        Logs detailed cache statistics including:
        - Cache read tokens (90% cost savings per token)
        - Cache write tokens (25% premium per token)
        - Cache hit rate (percentage of input tokens from cache)
        - Estimated cost savings from caching

        Args:
            usage: Token usage dictionary from model response
            session_id: Session identifier for log correlation
        """
        cache_read = usage.get("cacheReadInputTokens", 0)
        cache_write = usage.get("cacheWriteInputTokens", 0)
        input_tokens = usage.get("inputTokens", 0)
        output_tokens = usage.get("outputTokens", 0)

        # Only log if we have cache activity
        if cache_read or cache_write:
            # Calculate cache hit rate
            # Total cacheable tokens = cache_read + cache_write + uncached input tokens
            # Note: inputTokens in Bedrock response = tokens AFTER last cache breakpoint (uncached)
            total_input = cache_read + cache_write + input_tokens
            cache_hit_rate = (cache_read / total_input * 100) if total_input > 0 else 0

            # Estimate cost impact (relative to non-cached scenario)
            # Cache read: 10% of base cost (90% savings)
            # Cache write: 125% of base cost (25% premium)
            # Regular input: 100% of base cost
            #
            # Cost without caching: all tokens at 100%
            # Cost with caching: cache_read * 0.10 + cache_write * 1.25 + input * 1.0
            cost_without_cache = total_input  # Normalized to 1.0 per token
            cost_with_cache = (cache_read * 0.10) + (cache_write * 1.25) + input_tokens
            cost_savings_pct = ((cost_without_cache - cost_with_cache) / cost_without_cache * 100) if cost_without_cache > 0 else 0

            logger.info(
                f"📦 Cache metrics [session={session_id[:8]}...]: "
                f"read={cache_read:,} tokens, write={cache_write:,} tokens, "
                f"uncached={input_tokens:,} tokens, output={output_tokens:,} tokens | "
                f"hit_rate={cache_hit_rate:.1f}%, est_savings={cost_savings_pct:.1f}%"
            )

            # Log warning if cache write with no reads (first request or cache miss)
            if cache_write > 0 and cache_read == 0:
                logger.debug(f"📦 Cache write only (new cache entry or miss) - subsequent requests should see cache reads")
        else:
            # No cache activity - might be non-Bedrock model or caching disabled
            if input_tokens > 0:
                logger.info(
                    f"📦 No cache activity [session={session_id[:8]}...]: "
                    f"input={input_tokens:,} tokens, output={output_tokens:,} tokens "
                    f"(usage keys: {list(usage.keys())})"
                )

    def _flush_session(self, session_manager: Any) -> Optional[int]:
        """
        Flush session manager if it supports buffering

        Args:
            session_manager: Session manager instance

        Returns:
            Message ID of the flushed message, or None if unavailable
        """
        if hasattr(session_manager, "flush"):
            message_id = session_manager.flush()
            return message_id
        return None

    def _get_initial_message_count(self, session_manager: Any) -> int:
        """
        Get the GLOBAL initial message count BEFORE streaming starts.

        Returns the total number of messages across ALL agents (default + voice)
        in the session, because metadata retrieval in get_messages_from_cloud()
        uses global enumerate indices across all agents' messages.

        The agent-specific message_count (from TurnBasedSessionManager) only
        counts messages for the "default" agent, which causes index mismatches
        in mixed voice+text sessions.  We prefer list_messages() which returns
        ALL messages regardless of agent_id.

        Args:
            session_manager: Session manager instance

        Returns:
            int: Number of messages that existed before this stream started (0 if unknown)
        """
        try:
            count = self._count_stored_messages(session_manager, before=None)
        except Exception as e:
            logger.warning(f"Failed to get global message count: {e}")
            count = None
        if count is not None:
            logger.info(f"Using global list_messages count: {count}")
            return count
        return self._maintained_message_count(session_manager)

    def _start_history_count(self, session_manager: Any) -> HistoryCount:
        """This turn's message-index base, read off the critical path.

        Starts the same global ``list_messages`` count on a worker thread,
        restricted to messages created before now, and returns a handle each
        consumer awaits where it uses the index (see ``history_count.py``).
        With ``HISTORY_COUNT_PREFETCH_ENABLED=false`` the count is read here,
        inline, as before.
        """
        if not history_count_prefetch_enabled():
            return HistoryCount.resolved(self._get_initial_message_count(session_manager))
        # Captured before this turn appends anything: read on the worker it
        # could already include this turn's user message.
        fallback = self._maintained_message_count(session_manager)
        if self._resolve_session_id(session_manager) is None or self._resolve_list_messages(session_manager) is None:
            return HistoryCount.resolved(fallback)

        def _count(before: datetime) -> int:
            count = self._count_stored_messages(session_manager, before=before)
            return fallback if count is None else count

        return HistoryCount.start(_count, fallback=fallback)

    def _count_stored_messages(self, session_manager: Any, *, before: Optional[datetime]) -> Optional[int]:
        """The session's stored messages across every agent, created before
        ``before`` (all of them when None). None if the manager can't list."""
        # Prefer list_messages() for global count — it returns ALL messages
        # regardless of agent_id, matching how get_messages_from_cloud() retrieves them.
        session_id = self._resolve_session_id(session_manager)
        lister = self._resolve_list_messages(session_manager) if session_id else None
        if not lister:
            return None
        return count_created_before(lister(session_id, "default"), before)

    @staticmethod
    def _maintained_message_count(session_manager: Any) -> int:
        """The session manager's own running count (may undercount in mixed sessions)."""
        if hasattr(session_manager, "message_count"):
            count = session_manager.message_count
            logger.debug(f"Fallback to TurnBasedSessionManager.message_count: {count}")
            return count

        if hasattr(session_manager, "base_manager"):
            base_manager = session_manager.base_manager
            if hasattr(base_manager, "message_count"):
                count = base_manager.message_count
                logger.debug(f"Fallback to base_manager.message_count: {count}")
                return count

        logger.warning("Could not determine initial message count, defaulting to 0")
        return 0

    @staticmethod
    def _resolve_session_id(session_manager: Any) -> Optional[str]:
        """Extract session_id from a session manager."""
        for mgr in (session_manager, getattr(session_manager, "base_manager", None)):
            if mgr is None:
                continue
            if hasattr(mgr, "config") and hasattr(mgr.config, "session_id"):
                return mgr.config.session_id
            if hasattr(mgr, "session_id"):
                return mgr.session_id
        return None

    @staticmethod
    def _resolve_list_messages(session_manager: Any) -> Optional[callable]:
        """Find list_messages callable on a session manager."""
        for mgr in (session_manager, getattr(session_manager, "base_manager", None)):
            if mgr and hasattr(mgr, "list_messages"):
                return mgr.list_messages
        return None

    def _get_latest_message_id(self, session_manager: Any) -> Optional[int]:
        """
        Get the latest message ID from session manager without flushing

        This checks if messages have been flushed (e.g., during streaming when batch_size
        is reached) and returns the latest message ID if available.

        Args:
            session_manager: Session manager instance

        Returns:
            Latest message ID if available, or None
        """
        # Check if session manager has a method to get latest message ID without flushing
        if hasattr(session_manager, "_get_latest_message_id"):
            try:
                return session_manager._get_latest_message_id()
            except Exception:
                pass

        return None

    def _emergency_flush(self, session_manager: Any) -> None:
        """
        Emergency flush on error to prevent data loss

        Args:
            session_manager: Session manager instance
        """
        if hasattr(session_manager, "flush"):
            try:
                session_manager.flush()
            except Exception as flush_error:
                logger.error(f"Failed to emergency flush: {flush_error}")

    def _create_error_event(self, error_message: str) -> str:
        """
        Create SSE error event with structured format

        Args:
            error_message: Error message

        Returns:
            str: SSE formatted error event
        """
        # Create structured error event
        error_event = StreamErrorEvent(error=error_message, code=ErrorCode.STREAM_ERROR, detail=None, recoverable=False)
        return f"event: error\ndata: {json.dumps(error_event.model_dump(exclude_none=True))}\n\n"

    async def _store_turn_call_metadata(
        self,
        *,
        session_id: str,
        user_id: str,
        main_agent_wrapper: Any,
        calls: List[Tuple[int, int]],
        per_message_metadata: List[Dict[str, Any]],
        accumulated_metadata: Dict[str, Any],
        stream_start_time: float,
        stream_end_time: float,
        first_token_time: Optional[float],
        turn_started_at: Optional[float],
        citations: Optional[List],
        turn_agent_id: Optional[str],
        turn_project_id: Optional[str],
        turn_attachment_plan: Optional[Dict[str, Any]] = None,
        turn_pasted_chars: Optional[int] = None,
        attach_context_breakdown: bool = True,
        outcome: Optional[str] = None,
        empty_answer: bool = False,
    ) -> None:
        """Write one cost row per model call of this turn, in call order.

        ``calls`` pairs each call's index within the turn (its slot in
        ``per_message_metadata``, and the key the tool census, context ledger
        and prefix fingerprints are read by) with the message id its row is
        keyed to. Each row also bumps the session aggregates and the user's
        cost summary (``store_message_metadata``), so this is what puts a
        call in front of the quota and the cost dashboards.

        ``attach_context_breakdown`` is off for a failed turn: the breakdown
        describes the turn's last *attempted* call, which on a failure may be
        the one that never answered rather than the last row written.

        ``outcome`` is how the turn ended (:data:`TURN_OUTCOMES`) and goes on
        every row of the turn, so a filter on any one call sees it;
        ``empty_answer`` is a fact about the turn's final call and goes on the
        last row only, which is the one row per turn a count reads.
        """
        # Content-free tool census, read (not drained) per call so each
        # cost row carries the tools that call requested. None when the
        # wrapper has no hook (tests, older agents) or the census is off.
        tool_census_hook = getattr(main_agent_wrapper, "tool_census_hook", None)
        # Same discipline for the context ledger (window trims +
        # compaction decisions per call).
        context_ledger_hook = getattr(main_agent_wrapper, "context_ledger_hook", None)

        # Build list of metadata storage tasks for parallel execution
        metadata_tasks = []
        for position, (idx, msg_id) in enumerate(calls):
            is_last = position == len(calls) - 1
            # The hooks' index for this call counts retried attempts too (see
            # the `call_index` set at message_start); the message id does not.
            # Slots without one (interrupted-turn projection, older callers)
            # had no retry to account for.
            hook_index = (
                per_message_metadata[idx].get("call_index", idx)
                if idx < len(per_message_metadata)
                else idx
            )
            # Use individual metadata if we have it, otherwise use accumulated
            if idx < len(per_message_metadata):
                metadata_for_message = per_message_metadata[idx].copy()  # Copy to avoid mutation
                # Use per-message timing for accurate latency calculation
                # Each message has its own start_time, first_token_time, and end_time
                msg_start_time = metadata_for_message.get("start_time") or stream_start_time
                msg_end_time = metadata_for_message.get("end_time") or stream_end_time
                # Only this call's own first-byte time: its slot's metrics
                # (the provider's per-call figure, or the one the metadata
                # handler measured from this slot's first text delta). Never
                # the turn-level `accumulated_metadata` metrics or
                # `first_token_time`: the former is last-write-wins across
                # calls, so it holds the LAST call's time, and copying it onto
                # call 0 stamped a tool-only first call with a figure larger
                # than its own end-to-end latency. A call with no measurement
                # of its own stores None ("not measured").
                first_token_for_message = metadata_for_message.get("first_token_time")

                first_token_str = f"{first_token_for_message:.3f}" if first_token_for_message is not None else "None"
                logger.debug(f"📊 Message {idx} timing: start={msg_start_time:.3f}, first_token={first_token_str}, end={msg_end_time:.3f}")
            else:
                # Fallback to accumulated metadata and global timing (backward compatibility)
                metadata_for_message = accumulated_metadata
                msg_start_time = stream_start_time
                msg_end_time = stream_end_time
                first_token_for_message = first_token_time if idx == 0 else None

            logger.info(f"📊 Queuing message metadata for message_id={msg_id} (index {idx})")
            # Only attach citations to the first assistant message in the stream (RAG retrieval is for entire response)
            citations_for_message = citations if idx == 0 else None
            metadata_tasks.append(
                self._store_message_metadata(
                    session_id=session_id,
                    user_id=user_id,
                    message_id=msg_id,
                    accumulated_metadata=metadata_for_message,
                    stream_start_time=msg_start_time,
                    stream_end_time=msg_end_time,
                    first_token_time=first_token_for_message,
                    agent=main_agent_wrapper,  # Use wrapper instead of internal agent
                    citations=citations_for_message,  # Pass citations for persistence
                    call_index=hook_index,  # Nth model call of this turn (prefix fingerprint lookup)
                    # Turn-level, so only the LAST message carries it.
                    # The per-message `endToEndLatency` cannot stand in:
                    # it prefers the provider's own API-call time, so
                    # summing it across a turn silently drops tool
                    # execution and the pre-stream agent build — a turn
                    # the user watched for 9s would read as 3s.
                    turn_duration_ms=(
                        int((stream_end_time - (turn_started_at or stream_start_time)) * 1000)
                        if is_last
                        else None
                    ),
                    # The breakdown on the agent describes the turn's
                    # LAST model call (the hook overwrites it per call),
                    # so only the last message may carry it.
                    include_context_breakdown=attach_context_breakdown and is_last,
                    turn_agent_id=turn_agent_id,  # Which Agent ran this turn (#756)
                    turn_project_id=turn_project_id,
                    # The turn's attachment plan, on its last row only (a turn counts once there).
                    turn_attachment_plan=turn_attachment_plan if is_last else None,
                    # How much of the user's message was pasted, on the same row (a count only).
                    turn_pasted_chars=turn_pasted_chars if is_last else None,
                    turn_outcome=outcome,
                    empty_answer=empty_answer and is_last,
                    tool_loop_stop=(
                        per_message_metadata[idx].get("tool_loop_stop")
                        if is_last and idx < len(per_message_metadata)
                        else None
                    ),
                    tool_calls=(
                        tool_census_hook.tally_for_call(hook_index)
                        if tool_census_hook is not None else None
                    ),
                    context_ledger=(
                        context_ledger_hook.ledger_for_call(hook_index)
                        if context_ledger_hook is not None else None
                    ),
                )
            )

        # Execute metadata storage tasks SEQUENTIALLY, in call order.
        # The write path derives each call's cacheStatus from the
        # session's previous cost row; parallel writes would race the
        # turn's own rows and misclassify calls 2..N. These are
        # post-stream background writes, so the latency cost is
        # invisible to the user.
        for position, task in enumerate(metadata_tasks):
            try:
                await task
            except Exception as task_error:
                # Log but don't raise - metadata failures shouldn't break streaming
                logger.error(f"Failed to store metadata for message {calls[position][1]}: {task_error}")

        logger.info(f"✅ Message metadata stored for {len(calls)} assistant messages (sequential)")

    async def _archive_failed_turn(
        self,
        *,
        agent: Any,
        archive_anchor: Any,
        history_count: HistoryCount,
        session_id: str,
        user_id: str,
        original_message: Optional[str],
        turn_agent_id: Optional[str],
        turn_project_id: Optional[str],
    ) -> None:
        """Queue the archive of a turn that ended in an error or ran out of output.

        What the user asked and every answer the model finished, read from
        ``agent.messages``. The error notice is never in that list, so it is
        never archived: it is our text, not the conversation. Runs after
        ``done``. Best-effort: never raises.
        """
        try:
            from apis.shared.conversation_archive.live import schedule_turn_archive
            from apis.shared.feature_flags import conversation_index_enabled
            from apis.shared.sessions.metadata import session_is_deleted

            if not conversation_index_enabled():
                return
            messages = list(getattr(agent, "messages", None) or [])
            appended = appended_since(messages, archive_anchor)
            if not appended or await session_is_deleted(session_id, user_id):
                return
            schedule_turn_archive(
                messages=messages,
                user_id=user_id,
                session_id=session_id,
                turn_first_index=await history_count.resolve(),
                appended_count=appended,
                original_message=original_message,
                project_id=turn_project_id,
                assistant_id=turn_agent_id,
            )
        except Exception as e:  # noqa: BLE001 - archiving must never mask the error the user saw
            logger.error("Failed to schedule archive of failed turn: %s", e, exc_info=True)

    async def _record_failed_turn_usage(
        self,
        *,
        session_id: str,
        user_id: str,
        main_agent_wrapper: Any,
        history_count: HistoryCount,
        per_message_metadata: List[Dict[str, Any]],
        accumulated_metadata: Dict[str, Any],
        stream_start_time: float,
        first_token_time: Optional[float],
        turn_started_at: Optional[float],
        citations: Optional[List],
        turn_agent_id: Optional[str],
        turn_project_id: Optional[str],
        turn_attachment_plan: Optional[Dict[str, Any]] = None,
        turn_pasted_chars: Optional[int] = None,
    ) -> None:
        """Meter the model calls a failed turn made before it failed.

        A turn that ends in an error (a force-stop, an exception out of the
        agent stream, a max_tokens truncation, a coordinator exception) skips
        the success path's post-loop block, which is the only other caller of
        ``_store_message_metadata``. Before this, every call such a turn made
        was billed by the provider and seen by nothing of ours: no ``C#`` row,
        no session ``totalCost``, no user cost summary, so the quota never
        counted it. Observed in prod on a GPT-6 turn whose eighth model call
        failed mid-stream after seven succeeded between MCP tool calls.

        A call is metered exactly when the provider reported usage for it,
        which covers every completed call and the failed one only if its
        stream got as far as a usage event. That is also what keeps this
        honest under retries: a retried attempt that failed before reporting
        usage has an empty slot and writes nothing, and ``.update()`` on a slot
        is last-write-wins, so no usage is ever summed twice. A turn that fails
        on its first call before any usage writes no cost rows at all.

        Each call's row is keyed to the odd-position message id the success
        path uses. For the completed calls that is exact (Strands committed
        them); for a failed call with usage it is the position the synthetic
        error reply lands at.

        End-of-turn work, run after the error frames and ``done`` are already
        yielded, so the user sees the failure before any of these writes.
        Best-effort: never raises.
        """
        try:
            # The turn happened — the user message and the error reply are in
            # the conversation — so the session's activity advances like any
            # other turn's (messageCount, lastMessageAt, last model).
            await self._update_session_metadata(
                session_id=session_id,
                user_id=user_id,
                message_id=None,
                agent=main_agent_wrapper,
            )

            metered = [idx for idx, meta in enumerate(per_message_metadata) if meta.get("usage")]
            if not metered:
                logger.info(
                    "Failed turn for session %s reported no model usage; no cost rows written",
                    session_id,
                )
                return

            initial_message_count = await history_count.resolve()
            await self._store_turn_call_metadata(
                session_id=session_id,
                user_id=user_id,
                main_agent_wrapper=main_agent_wrapper,
                calls=[(idx, initial_message_count + 2 * idx + 1) for idx in metered],
                per_message_metadata=per_message_metadata,
                accumulated_metadata=accumulated_metadata,
                stream_start_time=stream_start_time,
                stream_end_time=time.time(),
                first_token_time=first_token_time,
                turn_started_at=turn_started_at,
                citations=citations,
                turn_agent_id=turn_agent_id,
                turn_project_id=turn_project_id,
                turn_attachment_plan=turn_attachment_plan,
                turn_pasted_chars=turn_pasted_chars,
                attach_context_breakdown=False,
                outcome="error",
            )
            logger.info(
                "📊 Metered failed turn for session %s: %d of %d model call(s) reported usage",
                session_id, len(metered), len(per_message_metadata),
            )
        except Exception as e:  # noqa: BLE001 - metering must never mask the error the user saw
            logger.error(
                "Failed to record usage for failed turn in session %s: %s",
                session_id, e, exc_info=True,
            )

    async def _store_metadata_parallel(
        self,
        session_id: str,
        user_id: str,
        message_id: int,
        accumulated_metadata: Dict[str, Any],
        stream_start_time: float,
        stream_end_time: float,
        first_token_time: Optional[float],
        agent: Any = None,
    ) -> None:
        """
        Store message and session metadata in parallel for better performance

        This method runs both storage operations concurrently using asyncio.gather(),
        reducing the total time spent on metadata persistence by ~50%.

        Args:
            session_id: Session identifier
            user_id: User identifier
            message_id: Message ID from session manager
            accumulated_metadata: Metadata collected during streaming
            stream_start_time: Timestamp when stream started
            stream_end_time: Timestamp when stream ended
            first_token_time: Timestamp of first token received
            agent: Agent instance for extracting model info
        """
        try:
            # Run both metadata storage operations in parallel
            # This reduces latency by executing both DB calls concurrently
            await asyncio.gather(
                self._store_message_metadata(
                    session_id=session_id,
                    user_id=user_id,
                    message_id=message_id,
                    accumulated_metadata=accumulated_metadata,
                    stream_start_time=stream_start_time,
                    stream_end_time=stream_end_time,
                    first_token_time=first_token_time,
                    agent=agent,
                ),
                self._update_session_metadata(session_id=session_id, user_id=user_id, message_id=message_id, agent=agent),
                return_exceptions=True,  # Don't fail entire operation if one fails
            )
        except Exception as e:
            # Log but don't raise - metadata storage failures shouldn't break streaming
            logger.error(f"Failed to store metadata in parallel: {e}")

    async def _store_message_metadata(
        self,
        session_id: str,
        user_id: str,
        message_id: Optional[int],
        accumulated_metadata: Dict[str, Any],
        stream_start_time: float,
        stream_end_time: float,
        first_token_time: Optional[float],
        agent: Any = None,
        citations: Optional[List] = None,
        call_index: Optional[int] = None,
        turn_agent_id: Optional[str] = None,
        turn_project_id: Optional[str] = None,
        turn_attachment_plan: Optional[Dict[str, Any]] = None,
        turn_pasted_chars: Optional[int] = None,
        tool_calls: Optional[Dict[str, Dict[str, int]]] = None,
        context_ledger: Optional[Dict[str, Any]] = None,
        turn_duration_ms: Optional[int] = None,
        include_context_breakdown: bool = False,
        call_kind: Optional[str] = None,
        prefix_fingerprint: Optional[Dict[str, Any]] = None,
        turn_outcome: Optional[str] = None,
        empty_answer: bool = False,
        call_attributes: Optional[Dict[str, Any]] = None,
        tool_loop_stop: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Store message-level metadata (token usage, latency, model info, citations)

        Args:
            session_id: Session identifier
            user_id: User identifier
            message_id: Message ID from session manager
            accumulated_metadata: Metadata collected during streaming
            stream_start_time: Timestamp when stream started
            stream_end_time: Timestamp when stream ended
            first_token_time: Timestamp of first token received
            agent: Agent instance for extracting model info
            citations: Optional list of citation dicts from RAG retrieval
            call_index: Index of this model call within the turn, used to
                look up the matching prompt-cache prefix fingerprint stashed
                by PrefixFingerprintHook. None → latest fingerprint (single-
                call paths like interrupted-turn persistence).
            call_kind: Set for a call that is not a turn (``"handoff_brief"``):
                recorded as ``callKind``, and the row is written with no
                ``messageId`` when ``message_id`` is None.
            call_attributes: With ``call_kind`` only: ids and numbers recorded on
                that call's row as they are (a brief's ``briefInstruction`` and
                ``briefInstructionVersion``). Never content.
            prefix_fingerprint: This call's fingerprint, for a caller that ran no
                hooks (the brief computes it over the request it sent).
            turn_outcome: How the turn this call belongs to ended, recorded as
                ``outcome`` (one of :data:`TURN_OUTCOMES`); None for a call
                that is not a turn's, which then carries no ``outcome``.
            empty_answer: Recorded as ``emptyAnswer: true`` — the turn
                completed and its final call streamed no text. Set by the
                caller on the turn's last row only.
            tool_loop_stop: Recorded as ``toolLoopStop`` (``tool_rounds`` or
                ``repeated_call``) when the tool-loop guard ended the turn. Set
                by the caller on the turn's last row only.

        Returns the row's derived cache observability (``cacheStatus`` …), or None
        when no row was written.
        """
        try:
            from apis.shared.sessions.models import Attribution, LatencyMetrics, MessageMetadata, ModelInfo, TokenUsage
            from apis.shared.sessions.metadata import store_message_metadata

            # Build TokenUsage if we have usage data
            token_usage = None
            if accumulated_metadata.get("usage"):
                usage_data = accumulated_metadata["usage"]
                token_usage = TokenUsage(
                    input_tokens=usage_data.get("inputTokens", 0),
                    output_tokens=usage_data.get("outputTokens", 0),
                    total_tokens=usage_data.get("totalTokens", 0),
                    cache_read_input_tokens=usage_data.get("cacheReadInputTokens"),
                    cache_write_input_tokens=usage_data.get("cacheWriteInputTokens"),
                )

            # Build LatencyMetrics if we have timing data
            latency_metrics = None
            time_to_first_token_ms = None
            end_to_end_latency_ms = None

            # Log timing values for debugging
            logger.info(
                f"📊 _store_message_metadata timing: first_token_time={first_token_time}, stream_start_time={stream_start_time}, stream_end_time={stream_end_time}"
            )
            logger.info(f"📊 _store_message_metadata metrics: {accumulated_metadata.get('metrics', {})}")

            # Get end-to-end latency from provider metrics if available (most accurate)
            # The provider's latencyMs is the total time for the API call
            provider_latency_ms = accumulated_metadata.get("metrics", {}).get("latencyMs")
            if provider_latency_ms:
                end_to_end_latency_ms = int(provider_latency_ms)
                logger.info(f"📊 Using provider latencyMs for E2E: {end_to_end_latency_ms}ms")
            else:
                # Fallback to calculated E2E from our timing
                end_to_end_latency_ms = int((stream_end_time - stream_start_time) * 1000)
                logger.info(f"📊 Calculated E2E latency: {end_to_end_latency_ms}ms")

            # Get time to first token. We persist `None` (not 0) when the
            # provider didn't emit `timeToFirstByteMs` and we couldn't
            # measure it locally — a real TTFT can never be 0ms, and any
            # downstream aggregation (averages, percentiles) needs to
            # distinguish "not measured" from a real value to avoid
            # pulling stats toward zero.
            if accumulated_metadata.get("metrics", {}).get("timeToFirstByteMs"):
                time_to_first_token_ms = int(accumulated_metadata["metrics"]["timeToFirstByteMs"])
                logger.info(f"📊 Using provider timeToFirstByteMs: {time_to_first_token_ms}ms")
            else:
                logger.info("📊 No TTFT available - provider did not send timeToFirstByteMs for this message")

            # Create latency metrics if we have at least E2E latency.
            # `time_to_first_token_ms` may be None — LatencyMetrics.time_to_first_token
            # is Optional, so this serializes as JSON null.
            if end_to_end_latency_ms is not None:
                latency_metrics = LatencyMetrics(
                    time_to_first_token=time_to_first_token_ms,
                    end_to_end_latency=end_to_end_latency_ms,
                )
                logger.info(f"📊 Created LatencyMetrics: TTFT={time_to_first_token_ms}ms, E2E={end_to_end_latency_ms}ms")
            else:
                # Log if we couldn't determine any latency
                logger.warning("Could not determine latency metrics - no latencyMs from provider and no timing data available")

            # Extract ModelInfo from agent and create pricing snapshot for cost tracking
            model_info = None
            pricing_snapshot = None
            cost = None
            context_window: Optional[int] = None
            long_context_threshold: Optional[int] = None
            long_context = False
            long_context_opt_in = False

            if agent and hasattr(agent, "model_config"):
                model_id = agent.model_config.model_id

                # Get pricing snapshot from managed models database
                pricing_snapshot = await self._get_pricing_snapshot(model_id)

                # Look up the model's max_input_tokens once so the bump of
                # session-level aggregates (for the chat cost badge) has a
                # context window value to persist alongside the latest
                # turn's input token count.
                try:
                    from apis.shared.costs.pricing_config import get_model_by_model_id
                    model_record = await get_model_by_model_id(model_id)
                    if model_record is not None:
                        max_input_tokens = getattr(model_record, "max_input_tokens", None)
                        if max_input_tokens:
                            context_window = int(max_input_tokens)
                        threshold = getattr(model_record, "long_context_threshold_tokens", None)
                        if isinstance(threshold, int) and threshold > 0:
                            long_context_threshold = threshold
                        # Matched against this row's window, so a turn that never
                        # reached its own decision can't take another model's.
                        from apis.shared.models.long_context import long_context_window

                        opted_window = None if call_kind else getattr(
                            getattr(agent, "session_manager", None), "long_context_window", None
                        )
                        if isinstance(opted_window, int) and opted_window == long_context_window(model_record):
                            context_window = opted_window
                            long_context_opt_in = True
                except Exception as ctx_err:
                    logger.debug(f"Skipping contextWindow capture for storage: {ctx_err}")

                # Extract provider from model config
                provider = None
                if hasattr(agent.model_config, "get_provider"):
                    provider = agent.model_config.get_provider().value

                model_info = ModelInfo(
                    model_id=model_id,
                    model_name=self._extract_model_name(model_id),
                    model_version=self._extract_model_version(model_id),
                    provider=provider,
                    pricing_snapshot=pricing_snapshot,
                )

                # Calculate cost if we have both usage and pricing
                if token_usage and pricing_snapshot:
                    cost_result = self._calculate_message_cost(
                        usage=accumulated_metadata.get("usage", {}),
                        pricing=pricing_snapshot,
                        long_ttl_static_prefix_tokens=self._long_ttl_static_prefix_tokens(
                            agent, getattr(agent, "agent", None)
                        ),
                    )
                    if cost_result is not None:
                        cost = cost_result
                        long_context = self._is_long_context_call(
                            accumulated_metadata.get("usage", {}), pricing_snapshot
                        )

                # Tokens spent, nothing charged: the row is written with no
                # cost, so the rollups and the user's quota never see it.
                if token_usage and cost is None:
                    reason = "calculation_failed" if pricing_snapshot else "no_pricing"
                    logger.warning(
                        f"Unmetered model call: model={model_id} reason={reason} — "
                        "usage recorded with no cost; not counted against quota"
                    )
                    from apis.shared.observability.emf import emit_unmetered_model_call

                    emit_unmetered_model_call(model_id, reason, surface="chat", session_id=session_id)

            # Create Attribution for cost tracking foundation
            attribution = Attribution(
                user_id=user_id,
                session_id=session_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                # organization_id will be added when multi-tenant billing is implemented
                # tags will be added for cost allocation features
            )

            # Create MessageMetadata
            if token_usage or latency_metrics or model_info or citations:
                # contextWindow is passed as an extra field (MessageMetadata
                # has extra="allow"); _bump_session_aggregates picks it up
                # via model_extra to denormalize onto the session row.
                metadata_kwargs: Dict[str, Any] = dict(
                    latency=latency_metrics,
                    token_usage=token_usage,
                    model_info=model_info,
                    attribution=attribution,
                    cost=cost,
                    citations=citations,
                )
                if context_window is not None:
                    metadata_kwargs["contextWindow"] = context_window
                if long_context_threshold is not None:
                    metadata_kwargs["longContextThreshold"] = long_context_threshold
                # Priced on the model's long-context row (every bucket at its
                # multiplier). Present only when true, so a scan can count the
                # calls that crossed the line without re-deriving the rule.
                if long_context:
                    metadata_kwargs["longContext"] = True
                # This call's usage was estimated, not reported: a field ->
                # method map naming what produced each figure. Present only on
                # the interrupted call's row (see `interrupted_usage`); its
                # presence is also what suppresses the cache classification
                # and `wastedUsd`, which must never be derived from a guess.
                usage_estimate = accumulated_metadata.get("usageEstimate")
                if usage_estimate:
                    metadata_kwargs["usageEstimated"] = usage_estimate
                # PR-5 experiment arm marker (extra field via extra="allow"),
                # so the cost anatomy can split 1h-static-prefix turns from
                # the 5m baseline without guessing from the write:read shape.
                try:
                    if agent is not None and getattr(agent, "model_config", None) is not None and \
                            getattr(agent.model_config, "long_ttl_static_prefix", lambda: False)():
                        metadata_kwargs["staticPrefixTtl"] = "1h"
                except Exception:  # noqa: BLE001
                    pass

                # Prompt-cache prefix fingerprints for this model call
                # (extra field via extra="allow"; persisted on the cost row
                # so cache misses are diagnosable component-by-component).
                strands_agent = getattr(agent, "agent", None) if agent is not None else None
                if prefix_fingerprint is None and strands_agent is not None:
                    prefix_fingerprint = get_prefix_fingerprint(strands_agent, call_index)
                if prefix_fingerprint:
                    metadata_kwargs["prefixFingerprints"] = prefix_fingerprint
                if call_kind:
                    metadata_kwargs["callKind"] = call_kind
                    for key, value in (call_attributes or {}).items():
                        metadata_kwargs.setdefault(key, value)
                # How the turn ended (release-ledger spec §5.1): a closed
                # vocabulary, no content. `emptyAnswer` is written only when
                # true, so its absence is the normal case and costs nothing.
                if turn_outcome in TURN_OUTCOMES:
                    metadata_kwargs["outcome"] = turn_outcome
                if empty_answer:
                    metadata_kwargs["emptyAnswer"] = True
                if tool_loop_stop:
                    metadata_kwargs["toolLoopStop"] = tool_loop_stop

                # Which Agent ran this turn (#756), as another extra field. An
                # `@`-mention swaps the Agent for one turn, which genuinely re-writes
                # the cache prefix; recording the id is what lets the cost surfaces tell
                # that deliberate swap apart from the nondeterministic-ordering
                # regression the fingerprints exist to catch. Both show
                # `toolConfigHash` and `systemPromptHash` flipping together, and nothing
                # else on the row distinguishes them.
                if turn_agent_id:
                    metadata_kwargs["turnAgentId"] = turn_agent_id
                # The rewind epoch this call ran at (rewind spec §6). The
                # metadata writer compares it with the previous call's to stamp
                # `rewound`, which explains the history re-write a rewind past
                # the cache TTL causes, the way `agentSwitched` explains a mention.
                turn_session_manager = getattr(agent, "session_manager", None)
                rewind_epoch = getattr(turn_session_manager, "_rewind_epoch", 0)
                if isinstance(rewind_epoch, int) and rewind_epoch > 0:
                    metadata_kwargs["rewindEpoch"] = rewind_epoch
                # The compaction level the turn ran on (compaction-threshold-
                # settings.md §3.8). Absent while the settings are off, and on
                # a call that is not a turn.
                compaction_level = None if call_kind else getattr(turn_session_manager, "compaction_level", None)
                if isinstance(compaction_level, str):
                    metadata_kwargs["compactionLevel"] = compaction_level
                # The user let this conversation past the model's price line, so
                # its long-context spend was chosen. Present only when true.
                if long_context_opt_in:
                    metadata_kwargs["longContextOptIn"] = True
                # A fork's first call says where it came from and whether its
                # history was seeded from the parent's live list (a cache hit is
                # possible) or restored from the stored copy (it is not), so the
                # spec's warm/cold claim is a row query. Consumed once.
                # A call that is not a turn leaves it for the fork's first real call.
                fork_marker = None if call_kind else getattr(turn_session_manager, "_pending_fork_marker", None)
                if isinstance(fork_marker, dict) and fork_marker:
                    metadata_kwargs.update(fork_marker)
                    turn_session_manager._pending_fork_marker = None
                # Shared Projects: which project this call is billed to. The metadata
                # writer reads it back to bump PROJECT#{id}/COST#{YYYY-MM}.
                if turn_project_id:
                    metadata_kwargs["projectId"] = turn_project_id
                # How each of the turn's attachments was delivered (the planner's
                # decision: modes, classes, reason codes, token estimates and
                # upload ids — never a filename). Turn-level, so only the last
                # row carries it. Written here, after the stream, never before
                # the first token.
                if turn_attachment_plan:
                    metadata_kwargs["attachmentPlan"] = turn_attachment_plan
                # Characters of the user's message that were pasted, as the composer
                # counted them (docs/one-pagers/idle-return-context.md). A number,
                # never text; on the turn's last row, like the attachment plan.
                if turn_pasted_chars:
                    metadata_kwargs["pastedChars"] = int(turn_pasted_chars)

                # Content-free tool census for this call (tool name → calls /
                # errors), another extra field. Read by the admin session
                # profile to show what the user was doing; tool names are
                # catalog ids, never content. Absent when the call requested
                # no tools or COST_DIAGNOSTICS_ENABLED=false.
                if tool_calls:
                    metadata_kwargs["toolCalls"] = tool_calls

                # What the call's output was made of: characters of answer
                # text, of streamed reasoning, and of the reasoning signature.
                # Lengths counted as the stream passed, never the text. Absent
                # when the call streamed neither or COST_DIAGNOSTICS_ENABLED=false.
                output_chars = self._output_chars(accumulated_metadata)
                if output_chars:
                    metadata_kwargs["outputChars"] = output_chars

                # Context ledger for this call: the conversation window's
                # cumulative trim count (a rise between consecutive rows is a
                # trim, i.e. a prefix re-write) and the compaction decisions
                # attributed to this call (see ContextLedgerHook), each with
                # the summary's token size. Plus the agent's stable prefix
                # split (system / tools tokens) so "how big is the static
                # prefix, and how much of it is tool schemas" is a stored
                # fact. All numbers.
                if context_ledger:
                    removed = context_ledger.get("windowRemovedMessages")
                    if removed is not None:
                        metadata_kwargs["windowRemovedMessages"] = removed
                    events = context_ledger.get("compactionEvents")
                    if events:
                        metadata_kwargs["compactionEvents"] = events
                    # document_read retrievals this call requested (calls /
                    # pages / bytes) — numbers read off the tool's own
                    # metadata, never the document.
                    reads = context_ledger.get("documentReads")
                    if reads:
                        metadata_kwargs["documentReads"] = reads
                    # Lookups into the stored copy of summarized turns. A count.
                    lookups = context_ledger.get("turnsLookups")
                    if lookups:
                        metadata_kwargs["turnsLookups"] = lookups
                if strands_agent is not None and cost_diagnostics_enabled():
                    # Reconciled against the prompt the provider actually
                    # billed: `toolTokens` is a residual between two
                    # estimators, and a split that claims more than the whole
                    # prompt is stale or corrupt, so it is dropped rather than
                    # stored as a fact (apis.shared.observability.prefix_tokens).
                    prefix_tokens = get_prefix_token_split(
                        strands_agent,
                        prompt_tokens=prompt_tokens_from_usage(
                            accumulated_metadata.get("usage")
                        ),
                    )
                    if prefix_tokens:
                        metadata_kwargs["prefixTokens"] = prefix_tokens
                    # The attachment footprint of the live context: inline
                    # documents (count, estimated tokens, format mix), digest
                    # stand-ins, and retrieved page slices. Flat fields so a
                    # query can split rows by hasDocuments / documentDigests
                    # without reading the conversation
                    # (docs/specs/document-context-offload.md §6.1).
                    try:
                        from agents.main_agent.session.document_context import summarize_document_context

                        index_of = getattr(turn_session_manager, "document_index", None)
                        footprint = summarize_document_context(
                            getattr(strands_agent, "messages", None),
                            index_of(getattr(getattr(agent, "model_config", None), "model_id", None))
                            if callable(index_of)
                            else None,
                        )
                        if footprint:
                            metadata_kwargs.update(footprint)
                    except Exception as doc_err:  # noqa: BLE001 - never block the cost row
                        logger.debug(f"Skipping document context summary: {doc_err}")

                # Turn-level: present only on the turn's last message, which
                # is where the SPA anchors the end-of-turn recap.
                if turn_duration_ms is not None:
                    metadata_kwargs["turn_duration_ms"] = turn_duration_ms

                # What filled the context window on this call — the same
                # payload the final `metadata` SSE carried — so the context
                # meter's breakdown survives a reload. Read off the agent, not
                # recomputed: this write runs after `done`, and costs nothing
                # the user waits on. Labels can name skills and MCP servers,
                # so it stays out of the admin CALL_ROW_PROJECTION (``label``
                # is a content-bearing path segment).
                if include_context_breakdown and strands_agent is not None:
                    breakdown = get_context_breakdown(strands_agent, itemized=True)
                    if breakdown:
                        metadata_kwargs["contextBreakdown"] = breakdown

                message_metadata = MessageMetadata(**metadata_kwargs)

                # Store metadata. The derived cache observability comes back for a
                # caller that records it elsewhere too (a handoff brief's HANDOFF# row).
                return await store_message_metadata(
                    session_id=session_id, user_id=user_id, message_id=message_id, message_metadata=message_metadata
                )

        except Exception as e:
            # Log but don't raise - metadata storage failures shouldn't break streaming
            logger.error(f"Failed to store message metadata: {e}")
        return None

    def _extract_model_name(self, model_id: str) -> str:
        """
        Extract human-readable model name from model ID

        Args:
            model_id: Full model identifier (e.g., "us.anthropic.claude-sonnet-4-5-20250929-v1:0")

        Returns:
            Human-readable name (e.g., "Claude Sonnet 4.5")
        """
        # Map model IDs to friendly names
        # TODO: Move to configuration file in future implementation
        model_name_map = {
            "claude-sonnet-4-5": "Claude Sonnet 4.5",
            "claude-opus-4": "Claude Opus 4",
            "claude-haiku-4-5": "Claude Haiku 4.5",
            "claude-3-5-sonnet": "Claude 3.5 Sonnet",
            "claude-3-opus": "Claude 3 Opus",
            "claude-3-haiku": "Claude 3 Haiku",
        }

        # Extract model name from ID
        for key, name in model_name_map.items():
            if key in model_id:
                return name

        # Fallback: return the model ID itself
        return model_id

    def _extract_model_version(self, model_id: str) -> Optional[str]:
        """
        Extract model version from model ID

        Args:
            model_id: Full model identifier

        Returns:
            Version string (e.g., "v1") or None
        """
        # Extract version from model ID (e.g., "v1:0" -> "v1")
        if ":0" in model_id:
            parts = model_id.split("-")
            for part in parts:
                if part.startswith("v") and ":" in part:
                    return part.split(":")[0]
        return None

    @staticmethod
    def _long_ttl_static_prefix_tokens(main_agent_wrapper: Any, strands_agent: Any) -> Optional[int]:
        """Size of the tools + system segment when it carries the 1h cache TTL, else ``None``.

        PR-5 (thresholds spec §3.6): Bedrock bills a 1h cache write at 2x base,
        not the 1.25x the catalog's cacheWritePricePerMtok carries, and usage
        does not split writes by TTL. The context-attribution breakdown knows
        the static segment's size, and the read count tells whether it was
        written this call (see CostCalculator.calculate_message_cost).
        """
        try:
            model_config = getattr(main_agent_wrapper, "model_config", None)
            predicate = getattr(model_config, "long_ttl_static_prefix", None)
            if not callable(predicate) or not predicate():
                return None
            from agents.main_agent.session.hooks.context_attribution import get_context_breakdown

            breakdown = get_context_breakdown(strands_agent) if strands_agent is not None else None
            if not breakdown:
                return None
            # Everything but the conversation is the static prefix — system,
            # tools, and the skills / memory rows itemized out of the system
            # total.
            total = 0
            for partition in breakdown.get("partitions", []) or []:
                if isinstance(partition, dict) and partition.get("key") != "messages":
                    total += int(partition.get("tokens") or 0)
            return total or None
        except Exception as e:  # noqa: BLE001
            logger.debug(f"long-TTL static prefix size unavailable: {e}")
            return None

    async def _get_pricing_snapshot(self, model_id: str) -> Optional[Dict[str, Any]]:
        """
        Get pricing snapshot from managed models database

        Args:
            model_id: Full model identifier

        Returns:
            PricingSnapshot dict or None if model not found
        """
        try:
            from apis.shared.costs.pricing_config import create_pricing_snapshot
            from apis.shared.sessions.models import PricingSnapshot

            # Get pricing snapshot from managed models
            snapshot_dict = await create_pricing_snapshot(model_id)
            if not snapshot_dict:
                logger.warning(f"No pricing found for model: {model_id}")
                return None

            # Convert to PricingSnapshot model for validation
            snapshot = PricingSnapshot.model_validate(snapshot_dict)
            return snapshot

        except Exception as e:
            logger.error(f"Failed to get pricing snapshot for {model_id}: {e}")
            return None

    @staticmethod
    def _is_long_context_call(usage: Dict[str, Any], pricing: Any) -> bool:
        """Whether this call billed on its model's long-context row."""
        try:
            from apis.shared.costs.calculator import CostCalculator

            pricing_dict = pricing.model_dump(by_alias=True) if hasattr(pricing, "model_dump") else (pricing or {})
            return CostCalculator.is_long_context(usage or {}, pricing_dict)
        except Exception:  # noqa: BLE001
            return False

    def _calculate_message_cost(
        self,
        usage: Dict[str, Any],
        pricing: Optional[Dict[str, Any]],
        long_ttl_static_prefix_tokens: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Calculate message cost from usage and pricing

        Args:
            usage: Token usage dict
            pricing: Pricing snapshot (PricingSnapshot model)

        Returns:
            Dict with total cost and breakdown, or None if pricing unavailable
        """
        if not pricing:
            return None

        try:
            from apis.shared.costs.calculator import CostCalculator

            # Convert PricingSnapshot model to dict for calculator
            if hasattr(pricing, "model_dump"):
                pricing_dict = pricing.model_dump(by_alias=True)
            else:
                pricing_dict = pricing

            total_cost, breakdown = CostCalculator.calculate_message_cost(
                usage, pricing_dict, long_ttl_static_prefix_tokens=long_ttl_static_prefix_tokens
            )
            return {
                "total": total_cost,
                "inputCost": breakdown.input_cost,
                "outputCost": breakdown.output_cost,
                "cacheReadCost": breakdown.cache_read_cost,
                "cacheWriteCost": breakdown.cache_write_cost,
            }

        except Exception as e:
            logger.error(f"Failed to calculate message cost: {e}")
            return None

    async def _calculate_streaming_cost(
        self,
        model_id: str,
        usage: Dict[str, Any],
        long_ttl_static_prefix_tokens: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Calculate cost for streaming response to send to client in real-time.

        This is a lightweight cost calculation used during streaming to show
        cost immediately in the UI. The full cost calculation with pricing
        snapshot is done in _store_message_metadata for persistence.

        Args:
            model_id: Model identifier
            usage: Token usage dict from streaming

        Returns:
            Dict with total cost and breakdown, or None if pricing unavailable
        """
        if not usage:
            return None

        try:
            # Get pricing snapshot for this model
            pricing = await self._get_pricing_snapshot(model_id)
            if not pricing:
                logger.warning(f"No pricing found for model {model_id}")
                return None

            # Log pricing for debugging
            if hasattr(pricing, "model_dump"):
                pricing_dict = pricing.model_dump(by_alias=True)
            else:
                pricing_dict = pricing
            logger.info(
                f"💰 Pricing for {model_id}: input=${pricing_dict.get('inputPricePerMtok', 0)}/M, output=${pricing_dict.get('outputPricePerMtok', 0)}/M, cache_read=${pricing_dict.get('cacheReadPricePerMtok', 0)}/M"
            )

            # Calculate cost using the calculator
            return self._calculate_message_cost(usage, pricing, long_ttl_static_prefix_tokens=long_ttl_static_prefix_tokens)

        except Exception as e:
            logger.warning(f"Failed to calculate streaming cost: {e}")
            return None

    async def _update_session_metadata(self, session_id: str, user_id: str, message_id: int, agent: Any = None) -> None:
        """Update per-turn session activity (lastMessageAt, messageCount, preferences).

        Delegates to ``update_session_activity``, which uses targeted writes
        so concurrent writers (title-gen, pending-interrupt persistence)
        cannot be clobbered. Pre-create is handled at /invocations entry, so
        no lazy-create branch is needed here.
        """
        try:
            import hashlib

            from apis.shared.sessions.metadata import update_session_activity

            last_model = None
            enabled_tools = None
            system_prompt_hash = None
            if agent and hasattr(agent, "model_config"):
                last_model = agent.model_config.model_id
                enabled_tools = getattr(agent, "enabled_tools", None)
                if hasattr(agent, "system_prompt") and agent.system_prompt:
                    system_prompt_hash = hashlib.md5(agent.system_prompt.encode()).hexdigest()[:16]
            else:
                logger.warning("⚠️ Agent is None or missing model_config — skipping preference update")

            await update_session_activity(
                session_id=session_id,
                user_id=user_id,
                last_model=last_model,
                enabled_tools=enabled_tools,
                system_prompt_hash=system_prompt_hash,
            )
        except Exception as e:
            logger.error(f"Failed to update session metadata: {e}", exc_info=True)
            # Don't raise — metadata failures shouldn't break streaming.
