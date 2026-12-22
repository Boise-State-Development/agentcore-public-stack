"""`run_agent_headless` — the F1 headless run entrypoint.

Given ``(user_id, prompt)`` and no live session: mint a per-owner bearer,
POST the AgentCore Runtime ``/invocations`` data plane, drain the SSE stream
server-side, pass the governance floor, and land the result as a retrievable
session. Every trigger (schedule worker, "Run now" route, A2A server,
webhook) is just a caller of this function.

A2A-readiness: the seam is ``(user_id, prompt, resolved config) → RunResult``
plus the optional ``on_event`` callback, which relays every typed SSE event
as it arrives — an A2A server front can map that stream onto task status
updates without a rewrite. Reminder from CLAUDE.md: if this is ever exposed
as an A2A server, its advertised ``capabilities`` MUST include
``streaming=True``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import httpx

from apis.shared.harness.auth import BearerAuthStrategy, HeadlessAuthError
from apis.shared.harness.governance import GovernanceFloor
from apis.shared.harness.models import RunResult
from apis.shared.harness.sse import InvocationStreamAccumulator, iter_sse_events
from apis.shared.scheduled_prompts.models import HEADLESS_SESSION_PREFIX

if TYPE_CHECKING:
    from apis.shared.scheduled_prompts.watch_triage import TriageVerdict, WatchTriageRequest
    from apis.shared.threads.sweep import ThreadSweepRequest


#: The triggers whose runs are unattended: their requests carry ``run_id`` / ``run_trigger``
#: for the Runtime's action audit (docs/specs/proactive-trust.md §7.2).
UNATTENDED_TRIGGERS = frozenset({"schedule", "run_now", "inbox_respond", "task"})
logger = logging.getLogger(__name__)

# Connect, write and pool timeouts for the Runtime request, as on the app-api
# chat proxy (`_PROXY_TIMEOUT_SECONDS`).
CONNECT_TIMEOUT_SECONDS = 300.0

# Longest gap between bytes from the Runtime. This is a *silence* limit, not a
# total: httpx applies it to each read. The Runtime sends nothing while a slow
# tool runs or a model thinks without streaming it (the Claude 5.x models
# stream a summary, see `_apply_thinking_binding`), so it must outlast the Runtime's own model read timeout
# (`RETRY_READ_TIMEOUT`, 600s) by enough for that timeout's explained error to
# arrive. Kept equal to the chat proxy's `_PROXY_READ_TIMEOUT_SECONDS`, so a
# headless run survives exactly the silences an attended turn survives
# (`test_harness_timeouts.py`).
DEFAULT_READ_TIMEOUT_SECONDS = 660.0

# Wall-clock cap on one run, however steadily it streams. The scheduled-runs
# worker Lambda times out at 15 minutes, and the dispatcher invokes it
# asynchronously, so a run Lambda kills is retried by Lambda and the prompt
# runs again. Ending the run a minute early lets the worker record a timeout
# instead. The SPA's `RUN_LOST_AFTER_MS` waits past this before it gives a
# "Run now" up as lost.
DEFAULT_MAX_DURATION_SECONDS = 840.0

OnEvent = Callable[[str, Dict[str, Any]], Awaitable[None]]

# ============================================================
# Runtime session affinity
# ============================================================

# AgentCore pins an invocation to a microVM by runtime session id. Send the
# same one for every turn of a conversation and those turns land on the same
# container; omit it and AWS assigns a fresh one per call, so anything held in
# process — notably the agent cache — is cold every turn.
RUNTIME_SESSION_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"

# Kill switch. Default ON; only the literal string "false" disables it — an
# empty or unset value stays enabled (workflow env vars can materialize as "").
# Turning it off restores per-call runtime sessions exactly.
AGENTCORE_SESSION_AFFINITY_ENABLED_ENV = "AGENTCORE_RUNTIME_SESSION_AFFINITY_ENABLED"


def runtime_session_affinity_enabled() -> bool:
    """Whether conversations pin their AgentCore runtime session."""
    return os.environ.get(AGENTCORE_SESSION_AFFINITY_ENABLED_ENV, "").lower() != "false"


def runtime_session_id_for(session_id: str, user_id: str) -> str:
    """Deterministic AgentCore runtime session id for one user's conversation.

    Hashed rather than passed through because the runtime session id has a
    charset and a **33-character minimum**, and our session ids meet neither
    reliably (they range from short prefixed strings to UUIDs). A hash is
    always valid, always the same for a given conversation — which is the
    whole point, since affinity requires byte-identical values across turns —
    and keeps our identifiers out of an AWS-side one.

    ⚠️ The user is part of the hash. A session id alone does not name a
    conversation: AgentCore Memory scopes history by actor, so two users can
    hold separate threads under one session id. Hashing the session id alone
    sent both users' turns to the same container and its in-process agent
    cache, which is how one user read another's live conversation on dev
    (2026-08-31). Per-user pinning means two users never share a container,
    whatever the session-id guards upstream do. The NUL separator keeps
    ``("ab", "c")`` and ``("a", "bc")`` apart.
    """
    digest = hashlib.sha256(f"{user_id}\x00{session_id}".encode("utf-8")).hexdigest()
    return f"sid-{digest}"  # 68 chars, [a-z0-9-] — inside the 33..128 window


def legacy_runtime_session_id_for(session_id: str) -> str:
    """The pre-per-user runtime session id, ``sid-<sha256(session_id)>``.

    Only for finding spans written before per-user pinning shipped (the
    feedback-eval judge's look-back). Never send it as a header. Delete it
    once every deployment has run per-user pinning for longer than that
    look-back (7 days).
    """
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return f"sid-{digest}"


def apply_runtime_session_header(
    headers: Dict[str, str], session_id: Optional[str], user_id: Optional[str]
) -> Dict[str, str]:
    """Add the affinity header to ``headers`` when we know the conversation.

    Mutates and returns ``headers`` so callers stay one-liners. A missing
    ``session_id`` or ``user_id``, or a disabled kill switch, is a no-op. That
    degrades to exactly the pre-affinity behavior (a fresh runtime session per
    call) rather than failing the turn, and never pins a turn without its user.
    """
    if not session_id or not user_id or not runtime_session_affinity_enabled():
        return headers
    headers[RUNTIME_SESSION_ID_HEADER] = runtime_session_id_for(session_id, user_id)
    return headers


def _build_http_client(read_timeout_seconds: float) -> httpx.AsyncClient:
    """Single seam where the runner's upstream client is constructed.

    Tests substitute a MockTransport-backed client here without patching
    the global ``httpx.AsyncClient`` symbol (same pattern as the chat
    proxy's ``_build_upstream_client``).
    """
    return httpx.AsyncClient(
        timeout=httpx.Timeout(CONNECT_TIMEOUT_SECONDS, read=read_timeout_seconds)
    )


def _minutes(seconds: float) -> str:
    """``660.0`` → ``"11 minutes"``; under two minutes stays in seconds."""
    if seconds < 120:
        return f"{seconds:.0f} seconds"
    return f"{seconds / 60:g} minutes"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def build_invocations_url(base_url: str) -> str:
    """Resolve the upstream `/invocations` URL from an INFERENCE_API_URL-style base.

    This is the single canonical resolver — the app-api chat proxy
    (`proxy_routes.py`) and the MCP Apps proxy import it from here.

    Cloud: the base is the AgentCore Runtime data plane
    (`https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<ARN>`),
    where `<ARN>` is unencoded in SSM. The data-plane route is
    `POST /runtimes/{agentRuntimeArn}/invocations?qualifier={qualifier}`
    with `{agentRuntimeArn}` as a single URL-encoded path segment — the
    ARN's literal `/` and `:` must be percent-encoded or AWS returns 404.
    A `qualifier` is also required; we use `DEFAULT`.

    Local dev: the base is `http://localhost:8001`, where `/invocations`
    is a real FastAPI route on inference-api directly. No encoding or
    qualifier needed.
    """
    parts = urlsplit(base_url)
    prefix = "/runtimes/"
    if parts.netloc.startswith("bedrock-agentcore.") and parts.path.startswith(prefix):
        arn = parts.path[len(prefix):]
        encoded_arn = quote(arn, safe="")
        return (
            f"{parts.scheme}://{parts.netloc}/runtimes/{encoded_arn}"
            "/invocations?qualifier=DEFAULT"
        )
    return f"{base_url}/invocations"


async def run_agent_headless(
    *,
    user_id: str,
    prompt: str,
    auth: BearerAuthStrategy,
    session_id: Optional[str] = None,
    run_id: Optional[str] = None,
    title: Optional[str] = None,
    model_id: Optional[str] = None,
    rag_assistant_id: Optional[str] = None,
    enabled_tools: Optional[List[str]] = None,
    agent_type: Optional[str] = None,
    inference_params: Optional[Dict[str, Any]] = None,
    file_upload_ids: Optional[List[str]] = None,
    enabled_skills: Optional[List[str]] = None,
    client_surface: Optional[str] = None,
    client_tools: Optional[List[Dict[str, Any]]] = None,
    interrupt_responses: Optional[List[Dict[str, Any]]] = None,
    run_mode: Optional[str] = None,
    static_prefix_ttl: Optional[str] = None,
    incognito: Optional[bool] = None,
    schedule_id: Optional[str] = None,
    act_without_asking: Optional[List[str]] = None,
    trigger: str = "manual",
    mark_unread: bool = True,
    invocations_base_url: Optional[str] = None,
    read_timeout_seconds: float = DEFAULT_READ_TIMEOUT_SECONDS,
    max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
    governance: Optional[GovernanceFloor] = None,
    on_event: Optional[OnEvent] = None,
    audit_started: bool = False,
    handoff_context: Optional[Dict[str, Any]] = None,
) -> RunResult:
    """Run one agent turn as ``user_id`` with no live session.

    ``handoff_context`` makes the turn a handoff target's first turn (a standing thread's task
    card, chief-of-staff-thread.md §9.4): the Runtime accepts and links it exactly as for a
    client's first turn.

    The run-config parameters (``model_id``, ``rag_assistant_id``,
    ``enabled_tools``, ``agent_type``, ``inference_params``,
    ``file_upload_ids``, ``enabled_skills``) mirror the existing
    ``InvocationRequest`` contract — the entrypoint resolves *no* new config
    type (scheduled-agent-runs.md decision #6). ``file_upload_ids`` name READY
    uploads in this session, as the SPA sends them after an upload completes;
    ``enabled_skills=None`` means every RBAC-accessible skill, as it does for
    the SPA.

    ``enabled_tools=None`` means "the user's defaults" — inference-api
    resolves it to **all RBAC-allowed tools** for the owner, exactly as an
    attended chat turn would. That is the right semantic for the attended
    "Run now" surface; *schedules* should instead snapshot an explicit tool
    list at creation time so a sleeping schedule's behavior doesn't shift
    when the catalog or the owner's grants change underneath it
    (spike-findings punch list #7 — enforce in the Phase B schedule model).

    Returns a ``RunResult`` in all outcomes except audit-start failure and
    ``HeadlessAuthError`` (both raise: a run we cannot audit or authenticate
    must not execute).

    ``run_mode="watch"`` asks the Runtime for a quiet watcher's run (it builds
    ``report``, docs/specs/quiet-watcher.md §3.3), and ``incognito=True`` makes
    the new conversation read long-term memory without adding to it. Both are
    sent only when given, so every other caller's payload is unchanged.
    ``static_prefix_ttl="1h"`` asks a watch run's agent to cache its tools and
    system prompt for an hour (quiet-watcher spec §6.2); the Runtime ignores it
    on any other run, and it too is sent only when given.
    ``mark_unread=False`` leaves the unread dot to the caller: the
    scheduled-runs worker sets it only on a watch run that notifies.

    A run whose ``trigger`` is unattended (``schedule``, ``run_now``,
    ``inbox_respond``) sends its ``run_id`` and ``run_trigger``, and a scheduled run
    its ``schedule_id`` as ``run_schedule_id``, so the Runtime's action audit records
    the run's calls that are not known to be read-only (docs/specs/proactive-trust.md
    §7). ``act_without_asking`` is a watch schedule's exemption list (§7.5). Any other
    trigger (an eval, a test) sends none of them, so its payload is unchanged.

    ``audit_started=True`` means the caller already wrote the start audit
    record for this ``run_id`` (via ``governance.on_run_start``) and the
    runner must not write it again. "Run now" does this so an audit failure
    is still returned to the caller before the turn moves to the background.
    """
    run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
    session_id = session_id or f"{HEADLESS_SESSION_PREFIX}{uuid.uuid4().hex[:16]}"
    governance = governance or GovernanceFloor()
    started_at = _now_iso()

    # F6a checkpoints 1 + 2 — before any token mint or model spend.
    if not audit_started:
        await governance.on_run_start(
            run_id=run_id,
            user_id=user_id,
            session_id=session_id,
            trigger=trigger,
            prompt=prompt,
        )
    await governance.check_input(prompt=prompt, user_id=user_id)

    result = RunResult(
        run_id=run_id,
        session_id=session_id,
        user_id=user_id,
        status="error",
        started_at=started_at,
    )

    try:
        bearer = await auth.mint_bearer_for_user(user_id)
    except HeadlessAuthError:
        result.finished_at = _now_iso()
        result.error = "auth: could not mint a bearer for the user"
        await governance.on_run_end(result=result)
        raise
    grant = getattr(auth, "last_grant", None)
    if grant is not None:
        result.grant_id = grant.grant_id
        result.grant_expires_at = grant.ttl
        result.grant_issued_at = grant.token_issued_at

    base_url = invocations_base_url or os.environ.get(
        "INFERENCE_API_URL", "http://localhost:8001"
    )
    url = build_invocations_url(base_url)
    payload: Dict[str, Any] = {
        "session_id": session_id,
        "message": prompt,
    }
    if model_id is not None:
        payload["model_id"] = model_id
    if rag_assistant_id is not None:
        payload["rag_assistant_id"] = rag_assistant_id
    if enabled_tools is not None:
        payload["enabled_tools"] = enabled_tools
    if agent_type is not None:
        payload["agent_type"] = agent_type
    if inference_params is not None:
        payload["inference_params"] = inference_params
    if file_upload_ids is not None:
        payload["file_upload_ids"] = file_upload_ids
    if enabled_skills is not None:
        payload["enabled_skills"] = enabled_skills
    # The terminal client's request fields (TUI_WEB_PARITY_SPEC), sent only when
    # given: ``client_tools`` declares tools the caller executes, and a resume
    # answers their ``client_tool_call`` pauses with ``interrupt_responses``.
    if client_surface is not None:
        payload["client_surface"] = client_surface
    if client_tools is not None:
        payload["client_tools"] = client_tools
    if interrupt_responses is not None:
        payload["interrupt_responses"] = interrupt_responses
    if run_mode is not None:
        payload["run_mode"] = run_mode
    if static_prefix_ttl is not None:
        payload["static_prefix_ttl"] = static_prefix_ttl
    if incognito is not None:
        payload["incognito"] = incognito
    if trigger in UNATTENDED_TRIGGERS:
        payload["run_id"] = run_id
        payload["run_trigger"] = trigger
        if schedule_id is not None and trigger == "schedule":
            payload["run_schedule_id"] = schedule_id
    if act_without_asking:
        payload["act_without_asking"] = list(act_without_asking)
    if handoff_context is not None:
        payload["handoff_context"] = handoff_context

    acc = InvocationStreamAccumulator()
    sent_at = time.monotonic()
    first_text_at: Optional[float] = None
    try:
        async with asyncio.timeout(max_duration_seconds), _build_http_client(
            read_timeout_seconds
        ) as client:
            async with client.stream(
                "POST",
                url,
                headers=apply_runtime_session_header(
                    {
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {bearer}",
                    },
                    session_id,
                    user_id,
                ),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    result.http_status = response.status_code
                    body = await response.aread()
                    result.error = (
                        f"HTTP {response.status_code}: "
                        f"{body.decode('utf-8', errors='replace')[:500]}"
                    )
                else:
                    async for name, data in iter_sse_events(
                        response.aiter_lines()
                    ):
                        acc.handle(name, data)
                        if (
                            first_text_at is None
                            and name == "content_block_delta"
                            and data.get("type") == "text"
                            and data.get("text")
                        ):
                            first_text_at = time.monotonic()
                        if on_event is not None:
                            await on_event(name, data)
    except httpx.TimeoutException:
        result.status = "timeout"
        result.error = (
            f"The agent sent nothing for {_minutes(read_timeout_seconds)}, "
            "so the run was stopped."
        )
    except TimeoutError:
        result.status = "timeout"
        result.error = (
            f"The run hit its {_minutes(max_duration_seconds)} limit and was stopped."
        )
    except httpx.HTTPError as exc:
        result.error = f"transport: {type(exc).__name__}: {exc}"

    result.client_duration_ms = int((time.monotonic() - sent_at) * 1000)
    if first_text_at is not None:
        result.client_first_token_ms = int((first_text_at - sent_at) * 1000)
    result.turn_duration_ms = acc.turn_duration_ms
    result.cost_usd = acc.cost_usd
    result.write_count = acc.write_count
    result.unclassified_count = acc.unclassified_count
    result.quota_exceeded = acc.quota_exceeded
    result.watch_probe = acc.watch_probe
    result.first_token_ms = acc.first_token_ms
    result.final_message = acc.final_message
    result.stop_reason = acc.stop_reason
    result.tool_trace = acc.tool_trace
    result.usage = acc.finalize_usage()
    result.oauth_required = acc.oauth_required
    result.client_tool_calls = acc.client_tool_calls
    result.pending_interrupt_ids = acc.pending_interrupt_ids
    result.title = acc.title
    result.events_seen = acc.events_seen
    if not result.error and acc.error:
        result.error_code = acc.error_code
        result.error_kind = acc.error_kind
        result.error_reason = acc.error_reason
    result.error = result.error or acc.error
    if result.status != "timeout":
        if result.error:
            result.status = "error"
        elif acc.oauth_required:
            result.status = "oauth_required"
        elif acc.client_tool_calls:
            result.status = "client_tool_call"
        elif acc.done and acc.pending_interrupt_ids:
            result.status = "needs_user"
        elif acc.done:
            result.status = "completed"
        else:
            result.status = "error"
            result.error = "stream ended without a done event"
    result.finished_at = _now_iso()

    # F6a checkpoint 3 — classify before delivery.
    await governance.classify_output(result=result)

    # Delivery (minimal F2): the runtime already persisted the session row,
    # messages, and an auto-generated title during the turn. Make the row's
    # existence unconditional (idempotent belt-and-braces for error paths)
    # and let an explicit caller title win over the generated one.
    try:
        from apis.shared.sessions.metadata import (
            ensure_session_metadata_exists,
            set_session_unread,
            update_session_title,
        )

        await ensure_session_metadata_exists(session_id, user_id)
        if title:
            await update_session_title(session_id, user_id, title)
            result.title = title

        # A background run produced a response the user wasn't watching — flag
        # the session unread so the sidebar shows a dot until they open it. Runs
        # *after* the SK-rotating writes above, on the row's final SK. Gated on a
        # successful completion (no dot for a failed or consent-blocked run) and
        # on the background triggers: "schedule" (unattended) and "run_now",
        # which is now fire-and-forget — the SPA hands the run to a background
        # tracker and the user keeps working elsewhere, so the result arrives
        # asynchronously in the sidebar just like a scheduled run. "manual" (the
        # default, used where a caller drains the result itself) stays excluded.
        # A caller that decides for itself (a watch run, quiet or not) passes
        # ``mark_unread=False``.
        # ``needs_user`` keeps the dot it always had (a paused run read as
        # ``completed``): the conversation holds the card the user must answer.
        if mark_unread and trigger in ("schedule", "run_now") and result.status in ("completed", "needs_user"):
            await set_session_unread(session_id, user_id, True)
    except Exception:
        logger.error(
            "Headless run %s: result delivery failed", run_id, exc_info=True
        )

    # F6a checkpoint 4 — outcome audit (best-effort inside).
    await governance.on_run_end(result=result)
    return result


#: A triage replays at most five read-only calls (10 s each) after a possibly cold microVM and
#: the probe's MCP pre-flight; past this the worker stops waiting and escalates.
WATCH_TRIAGE_MAX_DURATION_SECONDS = 120.0


async def run_watch_triage(
    *,
    user_id: str,
    session_id: str,
    request: "WatchTriageRequest",
    auth: BearerAuthStrategy,
    rag_assistant_id: Optional[str] = None,
    enabled_tools: Optional[List[str]] = None,
    invocations_base_url: Optional[str] = None,
    max_duration_seconds: float = WATCH_TRIAGE_MAX_DURATION_SECONDS,
) -> "Tuple[TriageVerdict, int]":
    """Ask the Runtime to triage a watcher's run (quiet-watcher triage §4.1): the verdict and its ms.

    Sent as ``user_id`` with the same bearer and the same Runtime session as the full run that
    follows (``session_id`` is that run's), with the run's tool selection fields, so the triage
    replays through the tools the full run would carry, on the microVM it will run on. Writes no
    audit row and spends no model call. Never raises except ``HeadlessAuthError`` (a run that
    can't authenticate must not execute, here as for the full run): every other failure, and a
    stream with no readable ``watch_triage_result``, is an escalation (``triage_failed``).
    """
    from apis.shared.scheduled_prompts.watch_triage import (
        TRIAGE_FAILED,
        WATCH_TRIAGE_EVENT,
        escalate,
        verdict_from_frame,
    )

    started = time.monotonic()
    bearer = await auth.mint_bearer_for_user(user_id)
    base_url = invocations_base_url or os.environ.get("INFERENCE_API_URL", "http://localhost:8001")
    payload: Dict[str, Any] = {
        "session_id": session_id,
        "watch_triage": request.model_dump(by_alias=True),
    }
    if rag_assistant_id is not None:
        payload["rag_assistant_id"] = rag_assistant_id
    if enabled_tools is not None:
        payload["enabled_tools"] = enabled_tools

    frame: Optional[Dict[str, Any]] = None
    try:
        async with asyncio.timeout(max_duration_seconds), _build_http_client(max_duration_seconds) as client:
            async with client.stream(
                "POST",
                build_invocations_url(base_url),
                headers=apply_runtime_session_header(
                    {"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
                    session_id,
                    user_id,
                ),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    logger.warning("Watch triage for %s: HTTP %s", request.schedule_id, response.status_code)
                else:
                    async for name, data in iter_sse_events(response.aiter_lines()):
                        if name == WATCH_TRIAGE_EVENT:
                            frame = data
    except (httpx.HTTPError, TimeoutError) as exc:
        logger.warning("Watch triage for %s did not finish: %s", request.schedule_id, type(exc).__name__)
    ms = int((time.monotonic() - started) * 1000)
    verdict = verdict_from_frame(frame) if frame is not None else escalate(TRIAGE_FAILED)
    return verdict, ms


#: The sweep's model call is limited to 20 s in the Runtime; this covers the request around it.
THREAD_SWEEP_MAX_DURATION_SECONDS = 45.0


async def run_thread_sweep(
    *,
    user_id: str,
    session_id: str,
    request: "ThreadSweepRequest",
    auth: BearerAuthStrategy,
    invocations_base_url: Optional[str] = None,
    max_duration_seconds: float = THREAD_SWEEP_MAX_DURATION_SECONDS,
) -> Optional[Dict[str, Any]]:
    """Ask the Runtime to sweep a standing thread's closed day (chief-of-staff-thread.md §7.2).

    Sent as ``user_id`` on ``session_id``, the posting run's own headless session, so it lands on
    that run's warm microVM. Returns the ``thread_sweep_result`` frame, or ``None`` when there was
    none (an HTTP error, a timeout, a stream without it). Never raises but ``HeadlessAuthError``.
    """
    from apis.shared.threads.sweep import THREAD_SWEEP_EVENT

    bearer = await auth.mint_bearer_for_user(user_id)
    base_url = invocations_base_url or os.environ.get("INFERENCE_API_URL", "http://localhost:8001")
    payload: Dict[str, Any] = {"session_id": session_id, "thread_sweep": request.model_dump(by_alias=True)}
    frame: Optional[Dict[str, Any]] = None
    try:
        async with asyncio.timeout(max_duration_seconds), _build_http_client(max_duration_seconds) as client:
            async with client.stream(
                "POST",
                build_invocations_url(base_url),
                headers=apply_runtime_session_header(
                    {"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
                    session_id,
                    user_id,
                ),
                json=payload,
            ) as response:
                if response.status_code >= 400:
                    logger.warning("Thread sweep: HTTP %s", response.status_code)
                else:
                    async for name, data in iter_sse_events(response.aiter_lines()):
                        if name == THREAD_SWEEP_EVENT:
                            frame = data
    except (httpx.HTTPError, TimeoutError) as exc:
        logger.warning("Thread sweep did not finish: %s", type(exc).__name__)
    return frame
