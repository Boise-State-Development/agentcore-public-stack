"""Metadata storage service for messages and conversations

This service handles storing message metadata (token usage, latency) after
streaming completes. It uses DynamoDB for storage.

Architecture:
- Cloud: Stores metadata in DynamoDB table specified by DYNAMODB_SESSIONS_METADATA_TABLE_NAME

Row families on the ``sessions-metadata`` table (PK = ``USER#{user_id}``; all
carry ``GSI_PK = SESSION#{session_id}`` so ``SessionLookupIndex`` lists one
session's rows by prefix):

    S#{session_id}                    session row (rollups, preferences, compaction state)
    C#{timestamp}#{uuid}              one model call's cost/usage record; ``messageId`` = the
                                      assistant message's 0-based index (``_store_message_metadata_cloud``)
    D#{session_id}#{message_id}       the user's original prompt text for display (``store_user_display_text``)
    F#{session_id}#{message_id}       the user's thumb on an assistant message — value ±1, optional
                                      reason code, timestamp; content-free (``apis.shared.sessions.feedback``).
                                      Same ``messageId`` as the ``C#`` row, so feedback joins the call's
                                      turn class on ``(sessionId, messageId)`` in one lookup.

``GSI_SK`` is ``META`` / ``C#{timestamp}`` / ``D#{message_id}`` / ``F#{message_id}``
respectively. Only ``C#`` / ``D#`` / ``F#`` rows carry a ``ttl``.
"""

import asyncio
import logging
import json
import math
import os
import base64
from dataclasses import dataclass

from apis.shared.aws_clients import get_dynamodb_table
from apis.shared.build_info import build_stamp
from apis.shared.sessions.ledger_rollups import (
    LEDGERED,
    PREFIX_UNRELATED_CALL_KINDS,
    live_ledger_writes_on,
)
from apis.shared.sessions.ledger_rollups import call_kind as ledger_call_kind
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional, Tuple
from decimal import Decimal

# Relative imports from shared sessions module
from .models import ExportReceipt, MessageMetadata, PausedTurnSnapshot, PendingInterrupt, SessionMetadata, SessionPreferences

# Preview-session helper — a dependency-free leaf in apis.shared so this
# module stays importable in the lean scheduled-runs Lambda image, which
# omits the agents/strands packages the old agents-side helper pulled in.
# The headless delivery path (ensure_session_metadata_exists) calls
# is_preview_session, so a lazy import would only defer the crash.
from .preview import is_preview_session
from apis.shared.feature_flags import standing_threads_enabled
from apis.shared.scheduled_prompts.models import is_headless_session
from .rewind import RewindState

# Stdlib-only normalizer for the conversation-search attributes written beside
# the title (titleLower, firstPrompt).
from .search_text import first_prompt_value, normalize_search_text

logger = logging.getLogger(__name__)

# How many recent call rows to read when looking for the predecessor whose cache
# entry a call could have hit (#753). Wide enough to see past one interleaved
# `@`-mention turn — including a tool-using one, which writes several rows — and
# small enough to stay a single cheap GSI query. When the same-prefix predecessor
# falls outside this window we classify conservatively as `miss_ttl_expired`
# rather than guessing, so widening it can only ever recover under-reported
# waste, never manufacture it. Side-call rows (a tool summary per tool batch,
# `PREFIX_UNRELATED_CALL_KINDS`) share the window and are dropped after the
# read, so it is twice the depth the chat rows alone need.
_CACHE_PREDECESSOR_LOOKBACK = 20


def _convert_floats_to_decimal(obj: Any) -> Any:
    """
    Recursively convert floats to Decimal for DynamoDB

    DynamoDB doesn't support float type, requires Decimal instead.
    """
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {k: _convert_floats_to_decimal(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_convert_floats_to_decimal(item) for item in obj]
    else:
        return obj


def _convert_decimal_to_float(obj: Any) -> Any:
    """
    Recursively convert Decimal to float for JSON serialization

    DynamoDB returns Decimal objects, which need to be converted back to float.
    """
    if isinstance(obj, Decimal):
        return float(obj)
    elif isinstance(obj, dict):
        return {k: _convert_decimal_to_float(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_convert_decimal_to_float(item) for item in obj]
    else:
        return obj


def _coerce_cost_total(raw: Any) -> float:
    """Normalize a ``MessageMetadata.cost`` value to a finite float total.

    ``MessageMetadata.cost`` is ``Optional[Union[float, Dict[str, float]]]`` —
    the streaming path stores a breakdown dict (``{"total": ..., "inputCost": ...}``)
    while the legacy path stores a bare float. Downstream summary writers
    only want the scalar total; passing the dict through caused
    ``Decimal(str(...))`` to throw ``ConversionSyntax`` at the DynamoDB
    boundary. NaN/inf and non-numeric values collapse to 0.0.
    """
    if isinstance(raw, dict):
        raw = raw.get("total")
    if raw is None:
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return value



async def store_message_metadata(
    session_id: str,
    user_id: str,
    message_id: Optional[int],
    message_metadata: MessageMetadata
) -> Dict[str, Any]:
    """
    Store message metadata after streaming completes

    Args:
        session_id: Session identifier
        user_id: User identifier
        message_id: Message number (1, 2, 3, ...), or None for a call that produced no
            message (a handoff brief, which carries ``callKind`` instead)
        message_metadata: MessageMetadata object to store

    Note:
        This should be called AFTER the session manager flushes messages,
        ensuring the message file exists before we try to update it.

    Returns:
        The derived prompt-cache observability written on the row (``cacheStatus`` …),
        or ``{}`` when it was skipped.
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    return await _store_message_metadata_cloud(
        session_id=session_id,
        user_id=user_id,
        message_id=message_id,
        message_metadata=message_metadata,
        table_name=sessions_metadata_table
    )



async def store_user_display_text(
    session_id: str,
    user_id: str,
    message_id: int,
    display_text: str,
) -> None:
    """
    Store the original user message text for clean UI display.

    When the prompt sent to the model differs from what the user typed
    (e.g. RAG augmentation, file attachment content blocks), this stores
    the original so the frontend can show the clean version. The full
    augmented prompt stays in AgentCore Memory for the LLM.

    Uses a D# (display) prefix SK pattern to separate from C# cost records.

    Args:
        session_id: Session identifier
        user_id: User identifier
        message_id: 0-based message index (user message position)
        display_text: Original user message before prompt modification
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    # Skip preview sessions
    if is_preview_session(session_id):
        return

    try:
        from datetime import datetime, timezone, timedelta

        table = get_dynamodb_table(sessions_metadata_table)

        timestamp = datetime.now(timezone.utc).isoformat()
        ttl = int((datetime.now(timezone.utc) + timedelta(days=365)).timestamp())

        item = {
            "PK": f"USER#{user_id}",
            "SK": f"D#{session_id}#{message_id}",
            "GSI_PK": f"SESSION#{session_id}",
            "GSI_SK": f"D#{message_id}",
            "sessionId": session_id,
            "messageId": message_id,
            "userId": user_id,
            "displayText": display_text,
            "timestamp": timestamp,
            "ttl": ttl,
        }

        table.put_item(Item=item)
        logger.info(f"💾 Stored displayText for user message {message_id} in session {session_id}")

    except Exception as e:
        # Non-critical: displayText is a UI enhancement, don't break the request
        logger.error(f"Failed to store user displayText: {e}", exc_info=True)


def get_user_display_text(session_id: str, user_id: str, message_id: int) -> Optional[str]:
    """The ``displayText`` stored for one user message, or None.

    Synchronous (call it through ``asyncio.to_thread``). Never raises: a
    missing table, row or attribute all read as "no display text".
    """
    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name or is_preview_session(session_id):
        return None
    try:
        response = get_dynamodb_table(table_name).get_item(
            Key={"PK": f"USER#{user_id}", "SK": f"D#{session_id}#{message_id}"},
            ProjectionExpression="displayText",
        )
    except Exception:  # noqa: BLE001
        logger.warning("Failed to read user displayText", exc_info=True)
        return None
    text = (response.get("Item") or {}).get("displayText")
    return text if isinstance(text, str) and text.strip() else None



async def _store_message_metadata_cloud(
    session_id: str,
    user_id: str,
    message_id: Optional[int],
    message_metadata: MessageMetadata,
    table_name: str
) -> Dict[str, Any]:
    """
    Store message metadata (cost record) in DynamoDB and update cost summary

    This stores cost/usage data as a separate record with C# prefix SK pattern.
    Cost records are independent of session records and persist even when sessions
    are deleted (for audit trail and billing accuracy).

    Args:
        session_id: Session identifier
        user_id: User identifier
        message_id: Message number (stored as attribute, not in SK)
        message_metadata: MessageMetadata to store
        table_name: DynamoDB table name from DYNAMODB_SESSIONS_METADATA_TABLE_NAME env var

    Schema:
        PK: USER#{user_id}
        SK: C#{timestamp}#{uuid}

        GSI1: UserTimestampIndex (time-range queries by user)
            GSI1PK: USER#{user_id}
            GSI1SK: {timestamp}

        GSI2: SessionLookupIndex (per-session cost queries)
            GSI_PK: SESSION#{session_id}
            GSI_SK: C#{timestamp}

    Benefits:
        - Clean separation from session records (S# prefix)
        - Time-ordered by default
        - Unique SK via UUID prevents collisions
        - Per-session cost queries via SessionLookupIndex GSI
        - Time-range queries via UserTimestampIndex GSI
        - TTL only affects cost records (sessions don't have ttl)
    """
    try:
        import uuid as uuid_lib
        from datetime import datetime, timezone, timedelta

        table = get_dynamodb_table(table_name)

        # Prepare item for DynamoDB
        metadata_dict = message_metadata.model_dump(by_alias=True, exclude_none=True)

        # Convert floats to Decimal for DynamoDB compatibility
        metadata_decimal = _convert_floats_to_decimal(metadata_dict)

        # Extract timestamp for SK and GSI
        timestamp = metadata_dict.get("attribution", {}).get("timestamp", datetime.now(timezone.utc).isoformat())

        # Derive prompt-cache observability (cacheStatus / wastedUsd) from
        # this call's usage + the session's previous cost row. Best-effort:
        # {} on any failure so it can never block the critical write.
        cache_observability = _derive_cache_observability(
            session_id=session_id,
            table=table,
            timestamp=timestamp,
            message_metadata=message_metadata,
        )

        # Generate unique ID for SK to prevent collisions
        unique_id = str(uuid_lib.uuid4())

        # Calculate TTL (365 days from now, matching AgentCore Memory retention)
        # Only cost records have TTL - sessions persist until soft-deleted
        ttl = int((datetime.now(timezone.utc) + timedelta(days=365)).timestamp())

        # Build item with new SK pattern
        item = {
            # Primary key with C# prefix for cost records
            "PK": f"USER#{user_id}",
            "SK": f"C#{timestamp}#{unique_id}",

            # GSI1 keys for UserTimestampIndex - enables time-range queries across all user messages
            "GSI1PK": f"USER#{user_id}",
            "GSI1SK": timestamp,

            # GSI keys for SessionLookupIndex - enables per-session cost queries
            "GSI_PK": f"SESSION#{session_id}",
            "GSI_SK": f"C#{timestamp}",

            # Session reference (for linking back to session)
            "sessionId": session_id,

            # Attribution
            "userId": user_id,
            "timestamp": timestamp,

            # TTL - only cost records have this attribute
            "ttl": ttl,

            # Which build of the service produced this call: `appVersion` and
            # `build` (docs/specs/release-ledger.md D1). Before the metadata so
            # a caller that knows better (the backfill) can override them.
            **build_stamp(),

            # Cost and usage metadata
            **metadata_decimal,

            # Derived prompt-cache observability (cacheStatus, cacheGapSeconds,
            # wastedUsd) — {} when derivation was skipped or failed
            **_convert_floats_to_decimal(cache_observability),
        }

        # A call that produced no message (a handoff brief, marked by ``callKind``) carries no
        # messageId: readers join feedback and per-turn views on it, and the source's last
        # turn's index would hand that answer's thumb to the brief (handoffs spec §4.5.1).
        if message_id is not None:
            item["messageId"] = message_id

        # Release ledger: mark a row the live writer will count, on this same put, so the
        # backfill can skip it whatever range it is given (docs/specs/release-ledger.md §7).
        if live_ledger_writes_on():
            item[LEDGERED] = True

        # Store in DynamoDB
        table.put_item(Item=item)

        logger.info(f"💾 Stored cost record in DynamoDB table {table_name}")
        logger.info(f"   Session: {session_id}, Message: {message_id}, SK: C#{timestamp}#{unique_id[:8]}...")

        # Per-call EMF metrics (CacheReadTokens / CacheWriteTokens /
        # AvoidableMiss / WastedUsd) for the fleet cache-efficiency
        # dashboard + alarm. Best-effort, never raises.
        _emit_cache_metrics(session_id, message_metadata, cache_observability)

        # Bump session-level aggregates (totalCost, lastContextTokens,
        # contextWindow, cache-efficiency counters) for the session-cost
        # badge and admin lists. Best-effort — drift is repaired by lazy
        # backfill on the next metadata read.
        await _bump_session_aggregates(
            session_id=session_id,
            user_id=user_id,
            message_metadata=message_metadata,
            table=table,
            cache_observability=cache_observability,
        )

        # Update pre-aggregated cost summary for fast quota checks
        # This is done asynchronously and non-blocking - failures don't affect the main flow
        await _update_cost_summary_async(
            user_id=user_id,
            timestamp=timestamp,
            message_metadata=message_metadata,
            ledger_row=item,
        )

        # Shared Projects: a call made by a project's harness also counts toward that
        # project's month. Best-effort, like every aggregate above.
        await _update_project_rollup_async(
            user_id=user_id,
            timestamp=timestamp,
            message_metadata=message_metadata,
        )

        return cache_observability

    except Exception as e:
        logger.error(f"Failed to store message metadata in DynamoDB: {e}", exc_info=True)
        # Propagate error - metadata storage is critical for cost tracking and audit trail
        from fastapi import HTTPException
        from apis.shared.errors import ErrorCode, create_error_response
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Failed to store message metadata in database",
                detail=str(e)
            )
        )



def _extract_cache_usage(message_metadata: MessageMetadata) -> Tuple[int, int]:
    """Return (cache_read_tokens, cache_write_tokens) from a metadata object."""
    token_usage = message_metadata.token_usage
    if not token_usage:
        return 0, 0
    return (
        token_usage.cache_read_input_tokens or 0,
        token_usage.cache_write_input_tokens or 0,
    )


def _usage_dict(message_metadata: MessageMetadata) -> Dict[str, int]:
    """The call's token usage in the calculator's camelCase shape."""
    usage = message_metadata.token_usage
    if usage is None:
        return {}
    return {
        "inputTokens": usage.input_tokens or 0,
        "outputTokens": usage.output_tokens or 0,
        "cacheReadInputTokens": usage.cache_read_input_tokens or 0,
        "cacheWriteInputTokens": usage.cache_write_input_tokens or 0,
    }


def _extract_pricing_dict(message_metadata: MessageMetadata) -> Optional[Dict[str, Any]]:
    """Return the rates this call was billed at, as a camelCase dict, or None.

    The row's ``pricingSnapshot`` passed through ``CostCalculator.rates_for_call``,
    so a call over its model's long-context threshold prices its ``wastedUsd`` at
    the long-context rates its cost was charged at.
    """
    if not message_metadata.model_info:
        return None
    pricing = message_metadata.model_info.pricing_snapshot
    if pricing is None:
        return None
    if hasattr(pricing, "model_dump"):
        pricing = pricing.model_dump(by_alias=True)
    from apis.shared.costs.calculator import CostCalculator

    return CostCalculator.rates_for_call(_usage_dict(message_metadata), pricing)


def _derive_cache_observability(
    session_id: str,
    table,
    timestamp: str,
    message_metadata: MessageMetadata,
) -> Dict[str, Any]:
    """Classify this model call's prompt-cache outcome against its predecessor.

    Reads a small window of the session's most recent ``C#`` cost rows (one GSI
    query) and derives:

    - ``cacheStatus``: first_write | hit | partial_miss | miss_ttl_expired |
      miss_avoidable | uncached (see ``apis.shared.observability.CacheStatus``),
      or ``estimated`` for a row whose usage was never reported — those return
      early, before the query, and are never classified.
    - ``cacheGapSeconds``: whole seconds since the previous call, when known.
    - ``cachePrefixGapSeconds``: seconds since the last call with the *same*
      prefix, when that is a different (older) call than the previous one.
    - ``wastedUsd``: for avoidable and partial misses, the re-written
      previously-cached prefix priced at the cache-write premium over the
      cache-read rate, using this row's own pricingSnapshot.
    - ``agentSwitched`` / ``modelSwitched``: set when this call ran on a
      different Agent / model than the previous call — an explained re-write
      (an ``@``-mention, a mid-conversation model switch). The waste stays in
      ``wastedUsd``; the flags let readers subtract it.
    - ``compactionRewrite`` / ``documentRewrite``: set when the call's own
      ``compactionEvents`` show the session manager changed its bytes on
      purpose before it was sent (a compaction cut; a document offload,
      rehydrate or image restore). Same discipline as the switches.
    - ``rewound``: set on the first call after a rewind (its ``rewindEpoch``
      is newer than the previous call's), the same kind of explanation.

    ⚠️ The predecessor that decides ``miss_avoidable`` vs ``miss_ttl_expired``
    is the last call with the **same toolConfig + system-prompt fingerprints**,
    not simply the last call (#753). Those are the only entries this call could
    have hit. Measuring the TTL against whatever ran most recently is wrong the
    moment two prefixes interleave in one session — which is exactly what an
    `@`-mention does — and it reported genuine TTL expiries as avoidable waste,
    inflating the metric that exists to catch nondeterministic prefix assembly.

    A row whose fingerprints carry ``extendsMessagesHashes`` (api-converse)
    also needs the predecessor's ``messagesHash`` to be in that list, and with
    no such predecessor it classifies as ``first_write``.

    The stream coordinator writes a turn's rows sequentially in call order,
    so within a multi-call turn each call sees its predecessor. Returns {}
    when there is no token usage to classify or on any failure — derivation
    must never block the critical cost-record write.
    """
    try:
        from boto3.dynamodb.conditions import Key
        from datetime import datetime

        from apis.shared.observability import (
            CacheStatus,
            RewriteCause,
            cache_ttl_seconds_for,
            classify_cache_status,
            compute_wasted_usd,
            deliberate_rewrite_cause,
            prompt_cache_observability_enabled,
        )

        # Kill switch: also skips the session cache rollups and (via the
        # empty dict) the EMF emission downstream.
        if not prompt_cache_observability_enabled():
            return {}

        if not message_metadata.token_usage:
            return {}

        cache_read, cache_write = _extract_cache_usage(message_metadata)

        # A call whose usage was never reported (an interrupted turn's cut
        # generation) carries estimated buckets, so there is nothing here to
        # classify. Say exactly that instead of deriving a status from the
        # estimate: `cacheStatus` is where a cache investigation starts, and a
        # confident-looking `first_write` or `miss_avoidable` on numbers nobody
        # measured would send it after the wrong call. `wastedUsd` stays zero
        # for the same reason — it is the metric the AvoidableMiss alarm reads.
        # The buckets themselves are still the row's best estimate of what was
        # billed, so the next call's own classification keeps its predecessor.
        if (message_metadata.model_extra or {}).get("usageEstimated"):
            return {"cacheStatus": CacheStatus.ESTIMATED.value, "wastedUsd": 0.0}

        # A side call (a title, a tool summary, a compaction summary, an
        # extraction) shares no prefix with the turn, so there is nothing to
        # classify, and its row must never be a chat call's predecessor (below).
        if _is_prefix_unrelated(_call_kind(message_metadata), message_metadata.model_extra):
            return {}

        # Recent cost rows for this session, newest first (GSI_SK = C#<timestamp>
        # sorts chronologically). We need a window rather than just the previous
        # call: the TTL question is "was the entry this call could have HIT still
        # alive", and that entry belongs to the most recent call with the *same
        # prefix*, which is not always the call immediately before. See #753.
        response = table.query(
            IndexName="SessionLookupIndex",
            KeyConditionExpression=(
                Key("GSI_PK").eq(f"SESSION#{session_id}")
                & Key("GSI_SK").begins_with("C#")
            ),
            ScanIndexForward=False,
            Limit=_CACHE_PREDECESSOR_LOOKBACK,
        )
        prev_items = [
            row
            for row in (_convert_decimal_to_float(item) for item in response.get("Items", []))
            if not _is_prefix_unrelated(row.get("callKind"), row)
        ]
        prev_row = prev_items[0] if prev_items else None

        try:
            current_dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (ValueError, AttributeError, TypeError):
            current_dt = None

        def _gap_to(row: Optional[Dict[str, Any]]) -> Optional[float]:
            if row is None or current_dt is None:
                return None
            try:
                row_dt = datetime.fromisoformat(str(row.get("timestamp")).replace("Z", "+00:00"))
            except (ValueError, AttributeError, TypeError):
                return None
            return (current_dt - row_dt).total_seconds()

        def _cached_prefix_of(row: Optional[Dict[str, Any]]) -> Optional[int]:
            if row is None:
                return None
            usage = row.get("tokenUsage") or {}
            return int(
                (usage.get("cacheReadInputTokens") or 0)
                + (usage.get("cacheWriteInputTokens") or 0)
            )

        prev_gap_seconds = _gap_to(prev_row)

        # The predecessor whose cache entry this call would actually have hit:
        # the newest row sharing this call's toolConfig + system-prompt prefix.
        # Both hashes are already persisted per row, so this costs no new data —
        # only a wider read of rows we were already indexing.
        own_prints = getattr(message_metadata, "prefixFingerprints", None) or {}
        own_key = (own_prints.get("toolConfigHash"), own_prints.get("systemPromptHash"))
        # Stateless callers (api-converse) opt into a stricter predecessor: a
        # row counts only if its whole message list is one this call's prompt
        # extends. Their rows share a per-key pseudo-session, where the same
        # system prompt does not mean the same prefix — a batch client sends
        # one system prompt with a different message each time, and there is
        # nothing to read. The runtime never sets this key, so chat rows are
        # matched exactly as before.
        extends = own_prints.get("extendsMessagesHashes")
        stateless = isinstance(extends, list)
        match_row: Optional[Dict[str, Any]] = None
        comparable = all(part is not None for part in own_key)
        if comparable:
            for row in prev_items:  # already newest-first
                row_prints = row.get("prefixFingerprints") or {}
                if (row_prints.get("toolConfigHash"), row_prints.get("systemPromptHash")) != own_key:
                    continue
                if stateless and row_prints.get("messagesHash") not in extends:
                    continue
                match_row = row
                break

        previous_call_exists = prev_row is not None
        if stateless and comparable and match_row is None:
            # No earlier request in the window is a prefix of this one, so no
            # cache entry existed for it to read: this is that prefix's first
            # write. `miss_ttl_expired` would assert an entry had existed and
            # lapsed, which for an unrelated stateless request is a guess.
            previous_call_exists = False
            classify_gap = None
            prev_cached_prefix = None
        elif not comparable:
            # No fingerprints on this call (hook disabled, or a non-Bedrock
            # provider): fall back to the previous call, which is what this
            # derivation did before #753.
            classify_gap = prev_gap_seconds
            prev_cached_prefix = _cached_prefix_of(prev_row)
        elif match_row is not None:
            classify_gap = _gap_to(match_row)
            prev_cached_prefix = _cached_prefix_of(match_row)
        else:
            # This prefix has no predecessor inside the lookback window, so any
            # entry for it is older than every row we just read. Pass None, which
            # classifies as `miss_ttl_expired` rather than `miss_avoidable`.
            # Deliberately the conservative direction: under-reporting waste
            # keeps the metric trustworthy, whereas crying wolf is what made it
            # useless. `prev_cached_prefix` still comes from the previous call so
            # the below-threshold `first_write` guard keeps working.
            classify_gap = None
            prev_cached_prefix = _cached_prefix_of(prev_row)

        # The TTL is the serving model's, not a module constant: Bedrock is a
        # ~5-minute sliding window, the OpenAI Responses API on bedrock-runtime
        # holds entries for 30 minutes when the request asks for them (explicit
        # mode) and about 10 best-effort otherwise (measured, `prompt_cache`).
        # Using 5 minutes for the latter calls a live entry expired, which
        # downgrades `partial_miss` to `hit` and `miss_avoidable` to
        # `miss_ttl_expired` — both zeroing `wastedUsd`.
        model_info = message_metadata.model_info
        provider = getattr(model_info, "provider", None)
        model_id = getattr(model_info, "model_id", None)
        ttl_seconds = cache_ttl_seconds_for(
            provider=provider,
            model_id=model_id,
            explicit_cache=_sent_explicit_cache(provider, model_id),
        )

        status = classify_cache_status(
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            previous_call_exists=previous_call_exists,
            gap_seconds=classify_gap,
            previous_cached_prefix_tokens=prev_cached_prefix,
            ttl_seconds=ttl_seconds,
        )
        wasted_usd = compute_wasted_usd(
            cache_status=status,
            cache_write_tokens=cache_write,
            previous_cached_prefix_tokens=prev_cached_prefix,
            pricing_snapshot=_extract_pricing_dict(message_metadata),
            cache_read_tokens=cache_read,
        )

        result: Dict[str, Any] = {
            "cacheStatus": status.value,
            "wastedUsd": round(wasted_usd, 6),
        }

        # #756 — was this prefix re-write *explained*?
        #
        # An `@`-mention hands one turn to a different Agent (Marketplace D11), which
        # swaps the system prompt and toolConfig and so genuinely re-writes the cache
        # prefix. That spend is real and stays in `wastedUsd` — hiding it would understate
        # the cost of the mention feature, which is a thing worth measuring on purpose.
        # What it must not do is look like the nondeterministic-ordering regression the
        # fingerprints exist to catch: both present as `toolConfigHash` and
        # `systemPromptHash` flipping together, and until now nothing on the row told them
        # apart, so expected traffic diluted the signal.
        #
        # Recorded here rather than derived on read because this is the only place that
        # already holds the predecessor row. Compared against the *previous call*, not the
        # same-prefix match above: the question is "did the Agent change from one turn to
        # the next", and the same-prefix row is by construction one that did not.
        own_agent = getattr(message_metadata, "turnAgentId", None)
        prev_agent = (prev_row or {}).get("turnAgentId")
        if prev_row is not None and own_agent != prev_agent:
            result["agentSwitched"] = True

        # And for a rewind (rewind spec §6): the first call after one re-sends
        # a shorter history than the call before it, so past the cache TTL it
        # re-writes the history while reading tools + system, which classifies
        # as `partial_miss`. Unavoidable, and the user's choice; the flag says
        # so. Same discipline again: the spend stays in `wastedUsd`.
        own_epoch = (message_metadata.model_extra or {}).get("rewindEpoch") or 0
        prev_epoch = (prev_row or {}).get("rewindEpoch") or 0
        if prev_row is not None and own_epoch > prev_epoch:
            result["rewound"] = True

        # The same question for the model. Each model has its own cache, so a
        # call on a different model than the one before it re-writes the whole
        # prefix even though the fingerprints match, and the classifier above
        # (which keys on the fingerprints) books it `miss_avoidable`. Since a
        # model switch continues the conversation in place, that is a routine,
        # user-chosen re-write — the dialog quoted its cost before the user
        # confirmed it. Same discipline as `agentSwitched`: the spend stays in
        # `wastedUsd`, the flag says it was explained.
        own_model = getattr(model_info, "model_id", None)
        prev_model = ((prev_row or {}).get("modelInfo") or {}).get("modelId")
        if prev_row is not None and own_model and prev_model and own_model != prev_model:
            result["modelSwitched"] = True

        # And for the session manager's own mutations: a compaction cut or a
        # document offload / rehydrate / image restore changed this call's
        # bytes before it was sent, on purpose. Read from the call's own
        # `compactionEvents` (already on the row, no read), with the same
        # rule the release ledger applies to stored rows
        # (`deliberate_rewrite_cause`). Same discipline: the spend stays in
        # `wastedUsd`, the flag says it was explained.
        cause = deliberate_rewrite_cause((message_metadata.model_extra or {}).get("compactionEvents"))
        if cause is RewriteCause.COMPACTION:
            result["compactionRewrite"] = True
        elif cause is RewriteCause.DOCUMENT:
            result["documentRewrite"] = True

        # `cacheGapSeconds` keeps its original meaning — seconds since the
        # previous call — because the anatomy page and its consumers read it as
        # a plain chronology. When the call that actually determined the verdict
        # was a different, older one, `cachePrefixGapSeconds` records that gap
        # too, so a status that looks inconsistent with the visible gap explains
        # itself instead of reading as a bug.
        if prev_gap_seconds is not None and prev_gap_seconds >= 0:
            result["cacheGapSeconds"] = int(prev_gap_seconds)
        if (
            classify_gap is not None
            and classify_gap >= 0
            and classify_gap != prev_gap_seconds
        ):
            result["cachePrefixGapSeconds"] = int(classify_gap)

        if status is CacheStatus.MISS_AVOIDABLE:
            logger.warning(
                "🔥 Avoidable prompt-cache miss: session=%s gap=%ss prefix_gap=%ss "
                "cacheWrite=%d wasted=$%.6f",
                session_id, result.get("cacheGapSeconds"),
                result.get("cachePrefixGapSeconds", result.get("cacheGapSeconds")),
                cache_write, wasted_usd,
            )
        elif status is CacheStatus.PARTIAL_MISS:
            # Logged at the same level as its full-miss sibling: the dollars are
            # the same, and this is the shape that spent 90% of a user's monthly
            # quota while every row said `hit`.
            logger.warning(
                "🔥 Partial prompt-cache miss: session=%s gap=%ss cacheRead=%d "
                "cacheWrite=%d (%.1fx) wasted=$%.6f",
                session_id, result.get("cacheGapSeconds"), cache_read, cache_write,
                (cache_write / cache_read) if cache_read else 0.0, wasted_usd,
            )
        return result

    except Exception as e:
        # JUSTIFICATION: cache classification is derived observability; the
        # authoritative usage numbers are already on the row. Never block the
        # cost-record write over it.
        logger.debug("Cache observability derivation skipped: %s", e)
        return {}


def _sent_explicit_cache(provider: Optional[str], model_id: Optional[str]) -> bool:
    """Whether an OpenAI Responses call sent explicit cache controls, by the transport's own rule.

    An env read and a name match, no I/O. Only asked for ``bedrock-responses``;
    every other provider has one window whatever this says.
    """
    if (provider or "").lower() != "bedrock-responses":
        return False
    from apis.shared.observability.prompt_cache import explicit_prompt_cache_enabled

    return explicit_prompt_cache_enabled(model_id)


def _is_prefix_unrelated(kind: Any, row: Optional[Mapping[str, Any]]) -> bool:
    """Whether a call shares no cached prefix with the turn (``PREFIX_UNRELATED_CALL_KINDS``).

    The ledger's own classification, so a ``document_extract`` row, which carries no
    ``callKind``, is named by its ``extract:`` message id.
    """
    return ledger_call_kind({**(row or {}), "callKind": kind}) in PREFIX_UNRELATED_CALL_KINDS


def _emit_cache_metrics(
    session_id: str,
    message_metadata: MessageMetadata,
    cache_observability: Dict[str, Any],
) -> None:
    """Emit per-call EMF metrics for the fleet cache dashboard. Never raises."""
    try:
        if _is_prefix_unrelated(_call_kind(message_metadata), message_metadata.model_extra):
            return
        from apis.shared.observability import (
            CacheStatus,
            emit_prompt_cache_metrics,
            prompt_cache_observability_enabled,
        )

        if not prompt_cache_observability_enabled():
            return

        if not message_metadata.token_usage:
            return

        cache_read, cache_write = _extract_cache_usage(message_metadata)
        status = cache_observability.get("cacheStatus")
        emit_prompt_cache_metrics(
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            avoidable_miss=status == CacheStatus.MISS_AVOIDABLE.value,
            partial_miss=status == CacheStatus.PARTIAL_MISS.value,
            wasted_usd=cache_observability.get("wastedUsd") or 0.0,
            model_id=message_metadata.model_info.model_id if message_metadata.model_info else None,
            session_id=session_id,
            cache_status=status,
            agent_switched=bool(cache_observability.get("agentSwitched")),
            model_switched=bool(cache_observability.get("modelSwitched")),
        )
    except Exception as e:  # noqa: BLE001 - metrics must never break the write path
        logger.debug("Cache EMF emission skipped: %s", e)


async def _update_project_rollup_async(
    user_id: str,
    timestamp: str,
    message_metadata: MessageMetadata,
) -> None:
    """Add this call to ``PROJECT#{id}/COST#{YYYY-MM}`` when it ran a project's harness.

    The project id rides on the row as the ``projectId`` extra (set per turn by the stream
    coordinator), exactly like ``turnAgentId``. Rows without one — every call that did not
    run a project harness — return immediately and touch nothing. Never raises: a missed
    rollup costs a number on a usage page, and the ``C#`` row it came from is still the
    source of truth.
    """
    project_id = (message_metadata.model_extra or {}).get("projectId")
    if not project_id:
        return
    try:
        import asyncio
        from datetime import datetime, timezone

        from apis.shared.projects.repository import ProjectRepository

        try:
            period = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).strftime("%Y-%m")
        except (ValueError, AttributeError):
            period = datetime.now(timezone.utc).strftime("%Y-%m")

        usage = message_metadata.token_usage
        await asyncio.to_thread(
            ProjectRepository().add_call_cost,
            project_id,
            user_id,
            period,
            Decimal(str(_coerce_cost_total(message_metadata.cost))),
            (usage.input_tokens or 0) if usage else 0,
            (usage.output_tokens or 0) if usage else 0,
            timestamp,
        )
    except Exception as e:
        logger.warning("Project cost rollup failed for project %s: %s", project_id, e)


async def _update_cost_summary_async(
    user_id: str,
    timestamp: str,
    message_metadata: MessageMetadata,
    ledger_row: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Update pre-aggregated cost summary (async, non-blocking)

    This atomically increments the user's cost summary in DynamoDB for <10ms quota checks.
    Uses atomic ADD operations for concurrent safety.
    Also updates per-model breakdown and calculates cache savings.

    Additionally triggers system-wide rollup updates (async, fire-and-forget) for:
    - Daily rollups (ROLLUP#DAILY)
    - Monthly rollups (ROLLUP#MONTHLY)
    - Per-model rollups (ROLLUP#MODEL)

    Args:
        user_id: User identifier
        timestamp: ISO timestamp of the message
        message_metadata: MessageMetadata containing cost, usage, and model info
        ledger_row: The ``C#`` item just written, for the release ledger's
            version-keyed rollups (``ledger_rollups``); None writes none.
    """
    try:
        import asyncio
        from datetime import datetime

        # Extract cost and usage from metadata. cost may be a breakdown dict
        # ({"total": ..., "inputCost": ...}) on the streaming path or a bare
        # float on the legacy path; the summary writer needs the scalar total.
        cost = _coerce_cost_total(message_metadata.cost)
        token_usage = message_metadata.token_usage

        usage_delta = {}
        cache_read_tokens = 0
        if token_usage:
            cache_read_tokens = token_usage.cache_read_input_tokens or 0
            usage_delta = {
                "inputTokens": token_usage.input_tokens or 0,
                "outputTokens": token_usage.output_tokens or 0,
                "cacheReadInputTokens": cache_read_tokens,
                "cacheWriteInputTokens": token_usage.cache_write_input_tokens or 0,
            }

        # Extract model info for per-model breakdown
        model_id = None
        model_name = None
        provider = None
        if message_metadata.model_info:
            model_id = message_metadata.model_info.model_id
            model_name = message_metadata.model_info.model_name
            provider = message_metadata.model_info.provider

        # Calculate cache savings from pricing snapshot
        # Savings = (cache_read_tokens * input_price) - (cache_read_tokens * cache_read_price)
        cache_savings = 0.0
        if cache_read_tokens > 0:
            logger.debug(f"🔍 Cache savings calculation: cache_read_tokens={cache_read_tokens}")
            if message_metadata.model_info:
                pricing = message_metadata.model_info.pricing_snapshot
                logger.debug(f"🔍 Pricing snapshot: {pricing}")
                if pricing:
                    # Get pricing values (handle both dict and Pydantic model)
                    if hasattr(pricing, 'model_dump'):
                        pricing_dict = pricing.model_dump(by_alias=True)
                    else:
                        pricing_dict = pricing
                    # A long-context call saved against long-context rates.
                    from apis.shared.costs.calculator import CostCalculator

                    pricing_dict = CostCalculator.rates_for_call(_usage_dict(message_metadata), pricing_dict)

                    logger.debug(f"🔍 Pricing dict: {pricing_dict}")

                    # `or 0` (not `.get(..., 0)`) — managed-model rows can
                    # store an explicit None for cache_read pricing, which
                    # would otherwise propagate into arithmetic below.
                    input_price = pricing_dict.get("inputPricePerMtok") or 0
                    cache_read_price = pricing_dict.get("cacheReadPricePerMtok") or 0

                    # Calculate savings: what we would have paid vs what we actually paid
                    standard_cost = (cache_read_tokens / 1_000_000) * input_price
                    actual_cache_cost = (cache_read_tokens / 1_000_000) * cache_read_price
                    cache_savings = standard_cost - actual_cache_cost

                    logger.info(
                        f"💰 Cache savings: ${cache_savings:.6f} "
                        f"({cache_read_tokens:,} tokens @ input=${input_price}/Mtok vs cache_read=${cache_read_price}/Mtok, "
                        f"standard_cost=${standard_cost:.6f}, actual_cache_cost=${actual_cache_cost:.6f})"
                    )
                else:
                    logger.warning(f"⚠️ No pricing snapshot available for cache savings calculation")
            else:
                logger.warning(f"⚠️ No model_info available for cache savings calculation")

        # Determine period key from timestamp (YYYY-MM format) and date (YYYY-MM-DD)
        try:
            dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            period = dt.strftime('%Y-%m')
            date = dt.strftime('%Y-%m-%d')
        except (ValueError, AttributeError):
            # Fallback to current month/day if timestamp parsing fails
            from datetime import timezone
            now = datetime.now(timezone.utc)
            period = now.strftime('%Y-%m')
            date = now.strftime('%Y-%m-%d')

        # Use storage abstraction for the atomic update
        from apis.shared.storage import get_metadata_storage
        storage = get_metadata_storage()

        await storage.update_user_cost_summary(
            user_id=user_id,
            period=period,
            cost_delta=cost,
            usage_delta=usage_delta,
            timestamp=timestamp,
            model_id=model_id,
            model_name=model_name,
            cache_savings_delta=cache_savings,
            provider=provider
        )

        model_info_str = f", model={model_id}" if model_id else ""
        savings_str = f", savings=${cache_savings:.6f}" if cache_savings > 0 else ""
        logger.info(f"📊 Updated cost summary: user={user_id}, period={period}, cost=${cost:.6f}{model_info_str}{savings_str}")

        # Fire-and-forget: Update system-wide rollups asynchronously
        # These updates don't block the main request flow
        asyncio.create_task(
            _update_system_rollups_async(
                user_id=user_id,
                period=period,
                date=date,
                cost=cost,
                usage_delta=usage_delta,
                cache_savings=cache_savings,
                model_id=model_id,
                model_name=model_name,
                provider=provider,
                ledger_row=ledger_row,
            )
        )

    except Exception as e:
        # JUSTIFICATION: Cost summary updates are fire-and-forget background operations.
        # They are called asynchronously after the main message storage completes.
        # Failures here should not break the user's chat request, but we log for monitoring.
        # The cost data is already stored in the primary cost record (C# prefix), so this
        # is just updating pre-aggregated summaries for faster quota checks.
        logger.error(f"Failed to update cost summary (non-critical): {e}", exc_info=True)



async def _update_system_rollups_async(
    user_id: str,
    period: str,
    date: str,
    cost: float,
    usage_delta: dict,
    cache_savings: float,
    model_id: str | None,
    model_name: str | None,
    provider: str | None,
    ledger_row: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Update system-wide rollups for admin dashboard (async, fire-and-forget)

    This updates:
    - Daily rollup (ROLLUP#DAILY, SK: YYYY-MM-DD)
    - Monthly rollup (ROLLUP#MONTHLY, SK: YYYY-MM)
    - Per-model rollup (ROLLUP#MODEL, SK: YYYY-MM#model_id)
    - While ``RELEASE_LEDGER_ENABLED`` is on, the release ledger's
      ``LEDGER#VERSION`` / ``#MODEL`` / ``#TOOL`` / ``#AGENT`` / ``#PROJECT``
      rows for ``ledger_row`` (docs/specs/release-ledger.md §5.2), concurrently
      with the ``ROLLUP#`` writes and with their failure semantics: each side
      logs and swallows its own errors, so neither can skip the other.

    These updates are non-blocking and failures don't affect the main request flow.
    The rollups support the admin cost dashboard with pre-aggregated system-wide metrics.

    Args:
        user_id: User identifier (for tracking unique active users)
        period: Monthly period (YYYY-MM)
        date: Daily date (YYYY-MM-DD)
        cost: Cost delta to add
        usage_delta: Token usage delta
        cache_savings: Cache savings delta
        model_id: Model identifier
        model_name: Human-readable model name
        provider: LLM provider
        ledger_row: The stored ``C#`` item, for the release ledger; None skips it.
    """
    import asyncio

    from apis.shared.sessions.ledger_rollups import bump_ledger_for_row

    await asyncio.gather(
        _bump_rollup_rows(
            user_id=user_id,
            period=period,
            date=date,
            cost=cost,
            usage_delta=usage_delta,
            cache_savings=cache_savings,
            model_id=model_id,
            model_name=model_name,
            provider=provider,
        ),
        bump_ledger_for_row(ledger_row),
    )


async def _bump_rollup_rows(
    user_id: str,
    period: str,
    date: str,
    cost: float,
    usage_delta: dict,
    cache_savings: float,
    model_id: str | None,
    model_name: str | None,
    provider: str | None,
) -> None:
    """The ``ROLLUP#DAILY`` / ``#MONTHLY`` / ``#MODEL`` bumps. Never raises."""
    try:
        # Check if we're using DynamoDB storage (rollups only make sense in cloud mode)
        system_rollup_table = os.environ.get("DYNAMODB_SYSTEM_ROLLUP_TABLE_NAME")
        if not system_rollup_table:
            logger.debug("System rollup table not configured, skipping rollup updates")
            return

        from apis.shared.storage.dynamodb_storage import DynamoDBStorage
        storage = DynamoDBStorage()

        # Track active users using conditional writes
        # Returns (is_new_today, is_new_this_month) - True if first request for that period
        is_new_today, is_new_this_month = await storage.track_active_user(
            user_id=user_id,
            period=period,
            date=date
        )

        # Update daily rollup
        await storage.update_daily_rollup(
            date=date,
            cost_delta=cost,
            usage_delta=usage_delta,
            is_new_user=is_new_today,
            model_id=model_id
        )

        # Update monthly rollup
        await storage.update_monthly_rollup(
            period=period,
            cost_delta=cost,
            usage_delta=usage_delta,
            cache_savings_delta=cache_savings,
            is_new_user=is_new_this_month,
            model_id=model_id
        )

        # Update per-model rollup if model info is available
        if model_id and model_name and provider:
            # Track active users per model separately (user may use multiple models)
            is_new_user_for_model = await storage.track_active_user_for_model(
                user_id=user_id,
                period=period,
                model_id=model_id
            )

            await storage.update_model_rollup(
                period=period,
                model_id=model_id,
                model_name=model_name,
                provider=provider,
                cost_delta=cost,
                usage_delta=usage_delta,
                is_new_user_for_model=is_new_user_for_model
            )

        logger.debug(f"📈 Updated system rollups: date={date}, period={period}, new_today={is_new_today}, new_month={is_new_this_month}")

    except Exception as e:
        # JUSTIFICATION: System rollup updates are supplementary analytics for admin dashboard.
        # They are fire-and-forget background operations that should not block user requests.
        # The primary cost data is already stored in individual cost records (C# prefix).
        # Rollup failures only affect admin dashboard aggregates, not user functionality.
        logger.error(f"Failed to update system rollups (non-critical): {e}", exc_info=True)



async def store_session_metadata(
    session_id: str,
    user_id: str,
    session_metadata: SessionMetadata
) -> None:
    """
    Store or update session metadata

    Args:
        session_id: Session identifier
        user_id: User identifier
        session_metadata: SessionMetadata object to store

    Note:
        This performs a deep merge - existing fields are preserved unless
        explicitly overwritten by new values.
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    await _store_session_metadata_cloud(
        session_id=session_id,
        user_id=user_id,
        session_metadata=session_metadata,
        table_name=sessions_metadata_table
    )



async def _store_session_metadata_cloud(
    session_id: str,
    user_id: str,
    session_metadata: SessionMetadata,
    table_name: str
) -> None:
    """
    Store session metadata in DynamoDB with new SK pattern

    This creates or updates the session record in DynamoDB.
    For updates where last_message_at changes, the record is moved (delete old, put new)
    because the SK contains the timestamp.

    Args:
        session_id: Session identifier
        user_id: User identifier
        session_metadata: SessionMetadata to store
        table_name: DynamoDB table name from DYNAMODB_SESSIONS_METADATA_TABLE_NAME env var

    Schema:
        PK: USER#{user_id}
        SK: S#ACTIVE#{last_message_at}#{session_id} (active sessions)
            S#DELETED#{deleted_at}#{session_id} (deleted sessions)

        GSI: SessionLookupIndex
            GSI_PK: SESSION#{session_id}
            GSI_SK: META

    This allows:
    - Querying all active sessions: begins_with(SK, 'S#ACTIVE#')
    - Sessions sorted by timestamp in SK (no in-memory sorting needed)
    - Direct session lookup via GSI
    """
    try:
        from botocore.exceptions import ClientError
        from datetime import datetime, timezone

        table = get_dynamodb_table(table_name)

        # First, check if session exists via GSI to get current SK
        existing_session = await _get_session_by_gsi(session_id, user_id, table)

        # A soft-deleted row is final (#1764). Callers rebuild the row from a
        # model, and a rebuilt model reads as active, so writing it would put
        # the recency keys back and return the deleted conversation to the
        # sidebar. Only SessionService.delete_session writes a tombstone.
        if existing_session and _row_is_deleted(existing_session):
            logger.warning(
                "store_session_metadata: session %s is deleted; write refused", session_id
            )
            return

        # Prepare item for DynamoDB. A model read back through get_session_metadata
        # carries the row's recency keys as extras; drop them so the keys written
        # below are derived from this write alone.
        item = session_metadata.model_dump(by_alias=True, exclude_none=True)
        # Pin keys are owned by set_session_pinned alone: a full-row write never
        # writes them, so a stale model can't resurrect a pin the user removed.
        for gsi_key in (*_RECENCY_KEY_ATTRS, *_PIN_KEY_ATTRS):
            item.pop(gsi_key, None)
        # The lexical search attribute follows the title on every full-row write
        # (the rename route, the first-turn create), never a stale copy of it.
        if isinstance(item.get('title'), str):
            item['titleLower'] = normalize_search_text(item['title'])

        # Convert floats to Decimal for DynamoDB compatibility
        item = _convert_floats_to_decimal(item)

        # Static SK (issue #175): identity no longer encodes lastMessageAt or status,
        # so the row never moves. active/deleted is the `status` attribute; recency
        # lives in the sparse SessionRecencyIndex (GSI4), present only while active.
        last_message_at = session_metadata.last_message_at or datetime.now(timezone.utc).isoformat()
        is_active = not session_metadata.deleted
        new_sk = _static_session_sk(session_id)

        # Build primary key
        pk = f'USER#{user_id}'

        # Add GSI keys for direct lookup
        item['GSI_PK'] = f'SESSION#{session_id}'
        item['GSI_SK'] = 'META'
        # Sparse recency keys — added for active, absent for deleted.
        item.update(_recency_gsi_keys(user_id, session_id, last_message_at, is_active))
        # ProjectSessionIndex (GSI5) rides beside GSI4 for project sessions. A write
        # without `preferences` leaves the row's map untouched, so the project id then
        # comes from the stored row.
        prefs_source = item if 'preferences' in item else (existing_session or {})
        project_keys = _project_gsi_keys(
            user_id, session_id, last_message_at, _preferences_project_id(prefs_source), is_active
        )
        item.update(project_keys)

        if existing_session:
            # Session exists - check if the (now static) SK needs to change, which
            # only happens when migrating a legacy row (S#ACTIVE#…/S#DELETED#…).
            old_sk = existing_session.get('SK')

            if old_sk and old_sk != new_sk:
                # Legacy row → migrate to the static SK. Deep-merge existing onto the
                # new item, but drop any stale recency keys so state drives them freshly.
                merged_item = _deep_merge(
                    {k: v for k, v in existing_session.items()
                     if k not in ('PK', 'SK', *_RECENCY_KEY_ATTRS)},
                    item
                )
                merged_item['PK'] = pk
                merged_item['SK'] = new_sk
                # Pin keys carry across the move, but a deleted session is never pinned.
                if not is_active:
                    for pin_key in _PIN_KEY_ATTRS:
                        merged_item.pop(pin_key, None)
                # The merge can surface a project id only the old row had.
                merged_item.update(_project_gsi_keys(
                    user_id, session_id, last_message_at,
                    _preferences_project_id(merged_item), is_active,
                ))

                # Put new SK first, then delete old — if the put fails the original
                # is untouched. This is the row's one-time migration move.
                logger.debug(f"🔄 Migrating session to static SK: old_sk={old_sk[:50]}...")
                try:
                    decimal_item = _convert_floats_to_decimal(merged_item)
                    table.put_item(Item=decimal_item)
                    table.delete_item(Key={'PK': pk, 'SK': old_sk})
                    logger.info(f"💾 Migrated session metadata to static SK")
                except Exception as move_error:
                    logger.error(f"Session migration failed - PK={pk}, old_SK={old_sk}, new_SK={new_sk}")
                    logger.error(f"Migration error: {move_error}")
                    raise
            else:
                # Already static — in-place update. GSI4 keys are SET when active and
                # REMOVEd when the session is (being) soft-deleted.
                update_expression_parts = []
                expression_attribute_names = {}
                expression_attribute_values = {}

                for key_name, value in item.items():
                    # Skip keys that are part of the primary key or GSI
                    if key_name in ['sessionId', 'userId', 'PK', 'SK']:
                        continue

                    placeholder_name = f"#{key_name}"
                    placeholder_value = f":{key_name}"

                    update_expression_parts.append(f"{placeholder_name} = {placeholder_value}")
                    expression_attribute_names[placeholder_name] = key_name
                    expression_attribute_values[placeholder_value] = value

                remove_parts = []
                stale_keys = [] if is_active else ['GSI4_PK', 'GSI4_SK', *_PIN_KEY_ATTRS]
                if not project_keys:
                    stale_keys += ['GSI5_PK', 'GSI5_SK']
                for gsi_key in stale_keys:
                    expression_attribute_names[f"#{gsi_key}"] = gsi_key
                    remove_parts.append(f"#{gsi_key}")

                update_expression = ""
                if update_expression_parts:
                    update_expression = "SET " + ", ".join(update_expression_parts)
                if remove_parts:
                    update_expression += (" " if update_expression else "") + "REMOVE " + ", ".join(remove_parts)

                if update_expression:
                    kwargs = {
                        'Key': {'PK': pk, 'SK': old_sk},
                        'UpdateExpression': update_expression,
                        'ExpressionAttributeNames': expression_attribute_names,
                    }
                    if expression_attribute_values:
                        kwargs['ExpressionAttributeValues'] = expression_attribute_values
                    table.update_item(**kwargs)
                logger.info(f"💾 Updated session metadata in DynamoDB table {table_name}")
        else:
            # New session - create with put_item at the static SK
            item['PK'] = pk
            item['SK'] = new_sk
            table.put_item(Item=item)
            logger.info(f"💾 Created session metadata in DynamoDB table {table_name}")

        logger.info(f"   Session: {session_id}, User: {user_id}")

    except Exception as e:
        logger.error(f"Failed to store session metadata in DynamoDB: {e}", exc_info=True)
        # Propagate error - session metadata storage is critical for session management
        from fastapi import HTTPException
        from apis.shared.errors import ErrorCode, create_error_response
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Failed to store session metadata in database",
                detail=str(e)
            )
        )


def _static_session_sk(session_id: str) -> str:
    """Target base sort key (issue #175): static — does NOT encode lastMessageAt,
    so the row never has to move. One row per session for its whole lifetime."""
    return f"S#{session_id}"


def _recency_gsi_keys(
    user_id: str, session_id: str, last_message_at: str, is_active: bool
) -> Dict[str, str]:
    """SessionRecencyIndex (GSI4) keys for newest-first active-session listing.

    Sparse: present only while the session is active, so soft-delete simply removes
    them and the row drops out of the recency list (mirrors DueScheduleIndex/GSI3).
    """
    if is_active:
        return {
            "GSI4_PK": f"USER#{user_id}",
            "GSI4_SK": f"{last_message_at}#{session_id}",
        }
    return {}


# Sparse index keys derived from a session row's state. Never read back as
# session fields, and never carried from one write to the next.
_RECENCY_KEY_ATTRS = ("GSI4_PK", "GSI4_SK", "GSI5_PK", "GSI5_SK")

PROJECT_SESSION_INDEX = "ProjectSessionIndex"

# PinnedSessionIndex (GSI6, issue #711): GSI6_PK = USER#{userId},
# GSI6_SK = {pinnedAt}#{sessionId}. Present only while pinned. Unlike the recency
# keys they are not derived from row state on each write: set_session_pinned is
# their only writer, row moves carry them, and soft-delete removes them.
PINNED_SESSION_INDEX = "PinnedSessionIndex"
_PIN_KEY_ATTRS = ("GSI6_PK", "GSI6_SK")


def _project_gsi_pk(project_id: str, user_id: str) -> str:
    return f"PROJECT#{project_id}#USER#{user_id}"


def _project_gsi_keys(
    user_id: str,
    session_id: str,
    last_message_at: str,
    project_id: Optional[str],
    is_active: bool,
) -> Dict[str, str]:
    """ProjectSessionIndex (GSI5) keys: one member's tasks in one project, newest first.

    The same recency sort key as GSI4, and present exactly when GSI4 is, but only
    for a session bound to a project (``preferences.projectId``).
    """
    if is_active and project_id:
        return {
            "GSI5_PK": _project_gsi_pk(project_id, user_id),
            "GSI5_SK": f"{last_message_at}#{session_id}",
        }
    return {}


def _preferences_project_id(row: Dict[str, Any]) -> Optional[str]:
    """``preferences.projectId`` of a raw row or dumped model, if any."""
    prefs = row.get("preferences")
    if isinstance(prefs, dict):
        return prefs.get("projectId") or None
    return None


def session_is_incognito(row: Optional[Dict[str, Any]], requested: bool = False) -> bool:
    """Whether a conversation is incognito (#1738): reads memory, never writes it.

    An existing row decides, whatever the request says: the flag is fixed when
    the row is created, because facts extracted from earlier turns can't be
    traced back to the conversation and removed. With no row yet (the first
    turn), the request's choice applies.
    """
    if row is None:
        return bool(requested)
    prefs = row.get("preferences")
    return isinstance(prefs, dict) and prefs.get("incognito") is True


async def ensure_session_metadata_exists(
    session_id: str,
    user_id: str,
    snapshot: Optional["SessionMetaSnapshot"] = None,
    incognito: bool = False,
) -> bool:
    """Idempotently create a session metadata row if it doesn't exist yet.

    Returns ``True`` when a new row was created (caller can use this as the
    "first turn" signal, e.g. to fire title generation).

    ``incognito`` is stamped on the new row's preferences. It has no effect on
    a row that already exists: a conversation can't become incognito later.

    Existence is gated on a ``SessionLookupIndex`` GSI lookup rather than a
    conditional ``put_item``: the main-table SK encodes ``lastMessageAt``
    (rotated each turn by ``update_session_activity`` to keep recency
    listing correct), so each call generates a different SK and an
    ``attribute_not_exists(PK)`` ConditionExpression would be evaluated
    against an item that never existed at that exact key — the put would
    always succeed and the same session would gain a new duplicate row
    every turn.

    The GSI is eventually consistent, so a residual race remains for
    genuinely concurrent first-turn requests for the same brand-new
    session_id. That window is bounded to the GSI replication lag (sub-
    100ms typical) and is the same one tracked alongside the schema
    change in issue #175.

    No-op for preview sessions, which intentionally skip persistence.
    """
    if is_preview_session(session_id):
        return False

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    try:
        from botocore.exceptions import ClientError
        from datetime import datetime, timezone

        table = get_dynamodb_table(sessions_metadata_table)

        # Catch a pre-existing row (legacy S#ACTIVE#… or already-migrated S#{id}) so
        # we don't create a second row for the same session.
        #
        # Both this and the ownership check below come out of ONE query when
        # the caller passes a snapshot (PR-2) — they always could, since a
        # single `SessionLookupIndex` response contains every META row for the
        # session; `_get_session_by_gsi` just discarded the half the ownership
        # check needed. `snapshot=None` keeps both reads exactly as they were.
        existing = (
            snapshot.row if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if existing is not None:
            return False

        # A row exists but belongs to someone else — do NOT create a second one.
        # The put below would succeed (different PK, so attribute_not_exists
        # can't see the other row) and fork the session id across two users.
        # The invocations route rejects these turns outright; this is the
        # backstop for every other path that pre-creates metadata.
        owned_by_other = (
            snapshot.owned_by_other if snapshot is not None
            else await session_owned_by_other_user(session_id, user_id)
        )
        if owned_by_other:
            logger.warning(
                "Refusing to create metadata for session %s — already owned by another user",
                session_id,
            )
            return False

        now = datetime.now(timezone.utc).isoformat()
        item = {
            "PK": f"USER#{user_id}",
            "SK": _static_session_sk(session_id),
            "GSI_PK": f"SESSION#{session_id}",
            "GSI_SK": "META",
            **_recency_gsi_keys(user_id, session_id, now, is_active=True),
            "sessionId": session_id,
            "userId": user_id,
            "title": "New Conversation",
            "status": "active",
            "createdAt": now,
            "lastMessageAt": now,
            "messageCount": 0,
            "starred": False,
            "tags": [],
        }
        if incognito:
            item["preferences"] = {"incognito": True}

        # The SK is now deterministic (S#{session_id}), so attribute_not_exists is a
        # real idempotency guard (issue #175): two concurrent first turns compute the
        # same key and DynamoDB serialises the conditional put — one wins, the other
        # gets ConditionalCheckFailed. This closes the first-turn duplicate-row race
        # that the old timestamped SK made impossible to guard.
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                logger.info(f"Session {session_id} already exists (concurrent create); skipping")
                return False
            raise
        logger.info(f"💾 Pre-created session metadata for {session_id}")
        return True
    except Exception as e:
        # Best-effort: failures must not block the stream. update_session_activity
        # self-heals by retrying this call once if the row is missing post-stream.
        logger.error(f"ensure_session_metadata_exists failed: {e}", exc_info=True)
        return False


def create_session_row(
    session_id: str,
    user_id: str,
    *,
    title: str,
    preferences: Optional[Dict[str, Any]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Create a conversation's row before its first turn, as the worker does for a standing
    thread's daily session (chief-of-staff-thread.md §4.2, §6.2). Blocking.

    The same shape :func:`ensure_session_metadata_exists` writes, plus the caller's
    ``preferences`` (an Agent's or project's binding, so a reply from any client runs where
    the thread runs) and ``extra`` attributes. Conditional on the static key, so a second
    create of the same id writes nothing. Returns whether this call created it.
    """
    from botocore.exceptions import ClientError
    from datetime import datetime, timezone

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")
    now = datetime.now(timezone.utc).isoformat()
    prefs = {k: v for k, v in (preferences or {}).items() if v is not None}
    item: Dict[str, Any] = {
        "PK": f"USER#{user_id}",
        "SK": _static_session_sk(session_id),
        "GSI_PK": f"SESSION#{session_id}",
        "GSI_SK": "META",
        **_recency_gsi_keys(user_id, session_id, now, is_active=True),
        **_project_gsi_keys(user_id, session_id, now, prefs.get("projectId"), is_active=True),
        "sessionId": session_id,
        "userId": user_id,
        "title": title or "New Conversation",
        "status": "active",
        "createdAt": now,
        "lastMessageAt": now,
        "messageCount": 0,
        "starred": False,
        "tags": [],
    }
    if prefs:
        item["preferences"] = prefs
    for key, value in (extra or {}).items():
        if value is not None and key not in item:
            item[key] = value
    try:
        get_dynamodb_table(sessions_metadata_table).put_item(
            Item=item, ConditionExpression="attribute_not_exists(PK)"
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


async def update_session_title(
    session_id: str, user_id: str, title: str, first_prompt: Optional[str] = None
) -> None:
    """Update only the title attributes on the session row.

    Writes ``title`` and its search form ``titleLower`` together, and, when the
    caller has the conversation's opening prompt, ``firstPrompt`` (first 300
    normalized characters, set only if absent so a later title can never
    replace it). Both feed the lexical leg of conversation search
    (``docs/specs/conversation-search.md`` §5) and ride on this one write, so a
    title costs no extra round trip.

    Uses a targeted ``UpdateExpression`` so it can run concurrently with
    ``store_session_metadata`` (which does a full-row merge) without racing
    on other fields like ``messageCount`` or ``lastMessageAt``.

    One round trip in the common case: every row is born with the static
    ``S#{session_id}`` SK (issue #175), and this runs on a session's first
    turn, so the key is known without a lookup. A row still on a legacy
    timestamped SK fails the ``attribute_exists`` guard and falls back to
    resolving the SK through the GSI.

    No-op when the session row doesn't exist (preview sessions, sessions
    deleted mid-turn).
    """
    if is_preview_session(session_id):
        return

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    try:
        from botocore.exceptions import ClientError

        table = get_dynamodb_table(sessions_metadata_table)
        update_expression, values = _title_update(title, first_prompt)

        try:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": _static_session_sk(session_id)},
                UpdateExpression=update_expression,
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues=values,
            )
            logger.info(f"💾 Updated title for session {session_id}")
            return
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info(f"update_session_title: session {session_id} not found, skipping")
            return
        sk = existing.get("SK")
        if not sk:
            logger.warning(f"update_session_title: session {session_id} has no SK")
            return

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression=update_expression,
            ExpressionAttributeValues=values,
        )
        logger.info(f"💾 Updated title for session {session_id}")
    except Exception as e:
        logger.error(f"update_session_title failed: {e}", exc_info=True)


def _title_update(title: str, first_prompt: Optional[str]) -> Tuple[str, Dict[str, Any]]:
    """The ``UpdateExpression`` for a title write, with its search attributes."""
    expression = "SET title = :t, titleLower = :tl"
    values: Dict[str, Any] = {":t": title, ":tl": normalize_search_text(title)}
    prompt = first_prompt_value(first_prompt)
    if prompt:
        expression += ", firstPrompt = if_not_exists(firstPrompt, :fp)"
        values[":fp"] = prompt
    return expression, values


async def set_session_unread(session_id: str, user_id: str, unread: bool) -> None:
    """Set (or clear) the durable ``unread`` flag on the session row.

    Targeted ``UpdateExpression`` on the current SK — mirrors
    ``update_session_title`` so it can run concurrently with the full-row
    merge without clobbering ``messageCount`` / ``lastMessageAt`` / ``title``.
    ``unread`` is NOT part of the SK, so no SK rotation is needed. Looks up the
    current SK via the GSI because the SK contains a timestamp.

    Set ``True`` from the unattended-run delivery path (a scheduled run the user
    didn't witness); cleared via ``mark_session_read`` when they open it.

    No-op when the session row doesn't exist (preview sessions, sessions
    deleted mid-turn) — best-effort, never raises.
    """
    if is_preview_session(session_id):
        return

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info(f"set_session_unread: session {session_id} not found, skipping")
            return
        sk = existing.get("SK")
        if not sk:
            logger.warning(f"set_session_unread: session {session_id} has no SK")
            return

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET unread = :u",
            ExpressionAttributeValues={":u": unread},
        )
        logger.info(f"💾 Set unread={unread} for session {session_id}")
    except Exception as e:
        logger.error(f"set_session_unread failed: {e}", exc_info=True)


async def mark_session_read(session_id: str, user_id: str) -> None:
    """Clear the ``unread`` flag on a session (user opened it).

    Thin wrapper over ``set_session_unread(..., False)`` — the read verb the
    app-api ``POST /sessions/{id}/read`` endpoint calls.
    """
    await set_session_unread(session_id, user_id, False)


async def mark_session_unread(session_id: str, user_id: str) -> None:
    """Set the ``unread`` flag on a session (user marked it unread manually).

    Thin wrapper over ``set_session_unread(..., True)`` — the unread verb the
    app-api ``POST /sessions/{id}/unread`` endpoint calls. Ownership is enforced
    inside ``set_session_unread`` via the per-user GSI lookup.
    """
    await set_session_unread(session_id, user_id, True)


PinResult = Literal["ok", "not_found", "project"]


async def set_session_pinned(session_id: str, user_id: str, pinned: bool) -> PinResult:
    """Pin or unpin one of the user's conversations (issue #711).

    Pinning writes the sparse PinnedSessionIndex keys with the pin time as the
    sort key (most recently pinned lists first); unpinning removes them. A
    targeted update on the current SK, so it never races the full-row writers.

    Returns ``"not_found"`` for a session the user doesn't own (or that is
    deleted) and ``"project"`` when pinning a project task: those already sit
    under their project in the sidebar, so they can't be pinned. Unpinning is
    always allowed and idempotent.
    """
    from datetime import datetime, timezone

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")
    table = get_dynamodb_table(sessions_metadata_table)

    existing = await _get_session_by_gsi(session_id, user_id, table)
    if not existing or not existing.get("SK") or existing.get("deleted") or existing.get("status") == "deleted":
        return "not_found"
    key = {"PK": f"USER#{user_id}", "SK": existing["SK"]}

    if not pinned:
        table.update_item(Key=key, UpdateExpression="REMOVE GSI6_PK, GSI6_SK")
        return "ok"

    if _preferences_project_id(existing):
        return "project"
    pinned_at = datetime.now(timezone.utc).isoformat()
    table.update_item(
        Key=key,
        UpdateExpression="SET GSI6_PK = :pk, GSI6_SK = :sk",
        ExpressionAttributeValues={":pk": f"USER#{user_id}", ":sk": f"{pinned_at}#{session_id}"},
    )
    return "ok"


async def list_pinned_sessions(user_id: str) -> List[Tuple[SessionMetadata, str]]:
    """The user's pinned conversations as ``(session, pinnedAt)``, most recently pinned first.

    Reads PinnedSessionIndex, which holds only pinned rows, so this is one small
    query regardless of how many conversations the user has. Empty while the
    index is absent or still building.
    """
    from boto3.dynamodb.conditions import Key
    from botocore.exceptions import ClientError

    from apis.shared.dynamo_errors import is_missing_index_error, log_missing_index

    table_name = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not table_name:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")
    table = get_dynamodb_table(table_name)

    params: Dict[str, Any] = {
        "IndexName": PINNED_SESSION_INDEX,
        "KeyConditionExpression": Key("GSI6_PK").eq(f"USER#{user_id}"),
        "ScanIndexForward": False,
    }
    pinned: List[Tuple[SessionMetadata, str]] = []
    try:
        while True:
            response = table.query(**params)
            for item in response["Items"]:
                pinned_at = str(item.get("GSI6_SK", "")).rsplit("#", 1)[0]
                metadata = _item_to_session_metadata(item)
                if metadata is None or metadata.deleted:
                    continue
                pinned.append((metadata, pinned_at))
            lek = response.get("LastEvaluatedKey")
            if not lek:
                return pinned
            params["ExclusiveStartKey"] = lek
    except ClientError as e:
        if is_missing_index_error(e):
            log_missing_index(PINNED_SESSION_INDEX, "pinned conversations")
            return []
        raise


async def update_session_activity(
    session_id: str,
    user_id: str,
    *,
    last_model: Optional[str] = None,
    enabled_tools: Optional[List[str]] = None,
    system_prompt_hash: Optional[str] = None,
) -> bool:
    """Per-turn session activity update with targeted writes.

    Increments ``messageCount``, advances ``lastMessageAt`` to now, and
    merges agent-derived preferences. No other attributes are written, so
    concurrent writers (``update_session_title``, ``add_pending_interrupt``)
    cannot be clobbered by this path.

    Phase A is a targeted ``UpdateExpression`` on the current SK. Phase B
    rotates the SK because ``lastMessageAt`` is encoded in it for recency
    listing — fresh-read after Phase A, put at the new SK, delete the old.
    The Phase B carry picks up any concurrent write that landed between
    Phase A and the fresh read; the residual race window is bounded to
    that small interval (full elimination requires the schema change in
    issue #175).

    Self-heals when the row is missing by calling
    ``ensure_session_metadata_exists`` and retrying the lookup once.
    No-op for preview sessions. Returns ``True`` when the update applied.
    """
    if is_preview_session(session_id):
        return False

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    try:
        from datetime import datetime, timezone

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            # Pre-create may have failed at /invocations entry — try once
            # more so we don't lose the session record entirely.
            await ensure_session_metadata_exists(session_id, user_id)
            existing = await _get_session_by_gsi(session_id, user_id, table)
            if not existing:
                logger.warning(
                    "update_session_activity: session %s missing and could not be created",
                    session_id,
                )
                return False

        # Deleted mid-turn (#1764): the SET below would restore the recency
        # keys and bring the conversation back to the sidebar.
        if _row_is_deleted(existing):
            logger.warning(
                "update_session_activity: session %s was deleted; activity not recorded",
                session_id,
            )
            return False

        old_sk = existing.get("SK")
        if not old_sk:
            logger.warning("update_session_activity: session %s has no SK", session_id)
            return False

        # Merge preferences: existing values take effect for keys the
        # caller didn't pass (e.g. assistantId set by the assistant-attach
        # flow). We replace the whole `preferences` map in one SET so the
        # update works whether the attribute exists yet or not — DynamoDB
        # disallows updating both a parent path and its children in the
        # same expression.
        existing_prefs_raw = existing.get("preferences") or {}
        try:
            existing_prefs = SessionPreferences.model_validate(existing_prefs_raw)
        except Exception:
            existing_prefs = SessionPreferences()
        prefs_dict = existing_prefs.model_dump(by_alias=False, exclude_none=True)
        if last_model is not None:
            prefs_dict["last_model"] = last_model
        if enabled_tools is not None:
            prefs_dict["enabled_tools"] = enabled_tools
        if system_prompt_hash is not None:
            prefs_dict["system_prompt_hash"] = system_prompt_hash
        merged_prefs = SessionPreferences(**prefs_dict).model_dump(by_alias=True, exclude_none=True)

        now = datetime.now(timezone.utc).isoformat()
        pk = f"USER#{user_id}"
        target_sk = _static_session_sk(session_id)
        gsi4 = _recency_gsi_keys(user_id, session_id, now, is_active=True)
        gsi5 = _project_gsi_keys(
            user_id, session_id, now, merged_prefs.get("projectId"), is_active=True
        )

        if old_sk == target_sk:
            # Already migrated (issue #175): pure in-place update — lastMessageAt is a
            # plain attribute and recency lives in GSI4_SK, so SET-ting GSI4_SK just
            # re-positions the index entry. No row move → no SK rotation → the
            # ghost-row race is structurally gone.
            set_clause = "SET lastMessageAt = :t, preferences = :p, GSI4_PK = :gp, GSI4_SK = :gs"
            values = {
                ":one": 1,
                ":t": now,
                ":p": _convert_floats_to_decimal(merged_prefs),
                ":gp": gsi4["GSI4_PK"],
                ":gs": gsi4["GSI4_SK"],
            }
            if gsi5:
                set_clause += ", GSI5_PK = :pp, GSI5_SK = :ps"
                values[":pp"] = gsi5["GSI5_PK"]
                values[":ps"] = gsi5["GSI5_SK"]
            table.update_item(
                Key={"PK": pk, "SK": target_sk},
                UpdateExpression="ADD messageCount :one " + set_clause,
                ExpressionAttributeValues=values,
            )
            logger.info("Updated session activity for %s (in-place, static SK)", session_id)
            return True

        # Legacy row — perform the row's FINAL rotation to the static SK, carrying any
        # concurrent write (e.g. title-gen) that landed since resolution, and populate
        # GSI4. After this the session is static forever and every update is in-place.
        fresh_resp = table.get_item(Key={"PK": pk, "SK": old_sk})
        fresh = fresh_resp.get("Item")
        if not fresh:
            logger.warning(
                "update_session_activity: row vanished before migration for %s", session_id
            )
            return True
        carried = {
            k: v for k, v in fresh.items() if k not in ("PK", "SK", *_RECENCY_KEY_ATTRS)
        }
        carried["lastMessageAt"] = now
        carried["messageCount"] = int(fresh.get("messageCount", 0) or 0) + 1
        carried["preferences"] = _convert_floats_to_decimal(merged_prefs)
        new_item = {"PK": pk, "SK": target_sk, **carried, **gsi4, **gsi5}
        table.put_item(Item=new_item)
        table.delete_item(Key={"PK": pk, "SK": old_sk})

        logger.info("Migrated + updated session activity for %s (legacy -> static SK)", session_id)
        return True
    except Exception as e:
        logger.error("update_session_activity failed for %s: %s", session_id, e, exc_info=True)
        return False


async def set_selected_prompt_id(
    session_id: str,
    user_id: str,
    prompt_id: Optional[str],
) -> bool:
    """Set ``preferences.selected_prompt_id`` on the session row, in place.

    Targeted SET on the existing row — does NOT rotate the SK, does NOT
    bump ``messageCount``. Safe to call alongside ``update_session_activity``
    in the same turn without double-counting.

    Self-heals via ``ensure_session_metadata_exists`` if the row is
    missing (first-turn-of-new-session case). No-op for preview sessions.
    Pass ``None`` to clear the preference.

    Returns ``True`` on success, ``False`` if the row could not be located
    or the update failed. Failures are logged, never raised — a missing
    preference write must not break a conversation turn.

    Concurrency: this is a Read-Modify-Write on the whole ``preferences``
    map. If another writer (``update_session_activity`` finishing a
    parallel turn, the BFF metadata PUT, etc.) lands between the GetItem
    and UpdateItem here, last-write-wins on the full map. The window is
    short and the same race already exists for every preference field
    written through ``update_session_activity``. The proper fix is a
    nested-attribute SET (``SET preferences.selectedPromptId = :p``),
    which DynamoDB supports but rejects when the parent map is missing —
    so we'd need to pre-create ``preferences`` everywhere first. Tracked
    separately from this feature.
    """
    if is_preview_session(session_id):
        return False

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set — skipping prompt-id persist")
        return False

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            await ensure_session_metadata_exists(session_id, user_id)
            existing = await _get_session_by_gsi(session_id, user_id, table)
            if not existing:
                logger.warning("set_selected_prompt_id: session %s could not be located", session_id)
                return False

        sk = existing.get("SK")
        if not sk:
            return False

        existing_prefs_raw = existing.get("preferences") or {}
        try:
            existing_prefs = SessionPreferences.model_validate(existing_prefs_raw)
        except Exception:
            existing_prefs = SessionPreferences()

        prefs_dict = existing_prefs.model_dump(by_alias=False, exclude_none=True)
        if prompt_id is None:
            prefs_dict.pop("selected_prompt_id", None)
        else:
            prefs_dict["selected_prompt_id"] = prompt_id

        # Idempotent no-op: skip the round-trip when the persisted value
        # already matches. Common for follow-up turns within the same
        # conversation, where the frontend re-sends the same selection.
        if existing_prefs.selected_prompt_id == prompt_id:
            return True

        merged_prefs = SessionPreferences(**prefs_dict).model_dump(
            by_alias=True, exclude_none=True
        )

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET preferences = :p",
            ExpressionAttributeValues={":p": _convert_floats_to_decimal(merged_prefs)},
        )
        return True
    except Exception as e:
        logger.error("set_selected_prompt_id failed for %s: %s", session_id, e, exc_info=True)
        return False


@dataclass(frozen=True)
class SessionMetaSnapshot:
    """One read of a session's ``META`` rows, shared by the whole preamble.

    WHY THIS EXISTS
    ---------------
    Measured on dev (docs/specs/turn-latency-preamble.md), a warm turn read
    this one item **eight times** before the first model call — the ownership
    guard, the attachment pop, the metadata pre-create, four stale-marker
    clears, and the quota session-notice — each on its own round trip. A GSI
    query from inside an AgentCore Runtime container costs **~53ms** (measured,
    not assumed: ``preamble.ownership`` is exactly one query and nothing else),
    so those reads were ~445ms of a ~455ms stage.

    This is the single read they now share.

    WHY IT IS PASSED EXPLICITLY, NOT CACHED
    ---------------------------------------
    An implicit per-request memo inside ``_get_session_by_gsi`` would be a
    smaller diff and the wrong shape. CLAUDE.md's rule — *never cache session
    state; per-session state must be re-read per turn and must never move
    backwards* — exists because this repo has shipped that bug twice (#741
    conversation history, #751 compaction state). A snapshot that callers opt
    into by passing it cannot leak into a caller that needs a fresh read; a
    memo keyed on the request can, and the failure is silent.

    So every consumer keeps working exactly as before when ``snapshot`` is
    ``None``, which is the default and what every non-preamble caller gets.

    ``row is None`` is a real answer ("this user has no META row"), not
    "unknown" — which is why consumers take the snapshot object rather than the
    row dict. Passing ``row`` alone would make "no row yet" indistinguishable
    from "nothing was prefetched", and a brand-new session would silently fall
    back to re-reading.
    """

    row: Optional[dict]
    """This user's ``META`` row, decimal-converted, or ``None`` if absent."""

    owned_by_other: bool
    """``META`` rows exist for this session and none of them are this user's."""


async def load_session_meta(session_id: str, user_id: str) -> SessionMetaSnapshot:
    """Read a session's ``META`` rows once, answering ownership and content.

    Replaces an ownership probe and a row lookup that were separate queries of
    the same index for the same key. Both answers come out of one response
    because they were always in it — ``_get_session_by_gsi`` simply discarded
    the information the ownership check needed (it returns ``None`` both for
    "no such session" and for "someone else's", which is the ambiguity
    ``session_owned_by_other_user`` exists to resolve).

    Best-effort in the same direction as the helpers it feeds: any failure
    yields ``row=None, owned_by_other=False``, i.e. "nothing known, nothing
    blocked". That matches what a failed ownership probe already did (fail
    open) and what a failed row read already did (treat as absent), so a
    DynamoDB outage degrades the preamble exactly as it did before.
    """
    empty = SessionMetaSnapshot(row=None, owned_by_other=False)

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table or is_preview_session(session_id):
        return empty

    try:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = get_dynamodb_table(sessions_metadata_table)

        response = table.query(
            IndexName="SessionLookupIndex",
            KeyConditionExpression=Key("GSI_PK").eq(f"SESSION#{session_id}")
            & Key("GSI_SK").eq("META"),
        )
        items = response.get("Items", []) or []
        if not items:
            return empty

        # Scan ALL rows for this user's rather than trusting items[0] — a
        # cross-user fork gives two rows sharing GSI_PK/GSI_SK, returned in an
        # unspecified order. Same reasoning as `_get_session_by_gsi`, which
        # this consolidates rather than replaces.
        mine = next((i for i in items if i.get("userId") == user_id), None)
        if mine is not None:
            return SessionMetaSnapshot(row=_convert_decimal_to_float(mine), owned_by_other=False)

        logger.warning("Session %s belongs to a different user", session_id)
        return SessionMetaSnapshot(row=None, owned_by_other=True)
    except Exception as e:
        logger.debug("Session meta load failed, treating as absent: %s", e)
        return empty


async def session_owned_by_other_user(session_id: str, user_id: str) -> bool:
    """Whether this session id already has a metadata row owned by someone else.

    WHY THIS EXISTS:
    `_get_session_by_gsi` returns None both for "no such session" and for
    "exists, but belongs to another user". Callers could not tell those apart,
    so `ensure_session_metadata_exists` read the second case as the first and
    created a SECOND metadata row on the same session id under the requester.
    Its `attribute_not_exists(PK)` guard cannot catch this: the new row has a
    different PK (`USER#{requester}`), so the conditional put succeeds.

    That is exactly what happened in prod on 2026-08-31 — someone opened the
    CIO's `/s/{sessionId}` link, the platform silently forked the session, and
    the resulting duplicate META row made the original owner's session resolve
    non-deterministically afterwards (see the item-scan in `_get_session_by_gsi`).

    It is ALSO a data-disclosure guard. An earlier version of this note said
    the second user always saw an empty thread because Memory is keyed by
    actor id. That was wrong. Runtime affinity then hashed the session id
    alone, so both users' turns reached the same container, and while the owner's agent
    was still cached there, ``_adopt_session_conversation`` matched on session
    id alone and aliased its live message list onto the second user's agent.
    On dev, 2026-08-31, a probe user read back the owner's content that way.
    The prod fork described above came 34 minutes after the owner's last turn,
    after the container had idled out, and the second user's call carried no
    history (``prefixFingerprints.messageCount == 1``). Runtime affinity now
    pins per ``(user, session)`` and adoption matches on the same pair.

    Returns True only when at least one META row exists AND none of them belong
    to `user_id` — so a session the caller legitimately owns is never blocked,
    including one that already has a fork attached to it.

    Best-effort: any failure returns False (fail open), because this guards a
    rare misuse and must never take the chat path down.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table or is_preview_session(session_id):
        return False

    try:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = get_dynamodb_table(sessions_metadata_table)

        response = table.query(
            IndexName="SessionLookupIndex",
            KeyConditionExpression=Key("GSI_PK").eq(f"SESSION#{session_id}")
            & Key("GSI_SK").eq("META"),
        )
        items = response.get("Items", [])
        if not items:
            return False

        return all(item.get("userId") != user_id for item in items)
    except Exception as e:
        logger.debug(f"Session ownership probe failed, allowing: {e}")
        return False


def _owned_session_row(items: List[Dict[str, Any]], session_id: str, user_id: str) -> Optional[dict]:
    """The caller's META row among a SessionLookupIndex query's items, or None."""
    if not items:
        return None

    # Scan ALL matching rows for this user's, rather than trusting items[0].
    #
    # A session id is supposed to have exactly one META row, but a
    # cross-user fork could create a second one (see
    # `session_owned_by_other_user`, and prod session 5f34d2b0 where it
    # actually happened). Both rows share GSI_PK/GSI_SK, so DynamoDB
    # returns them in an unspecified order — reading items[0] meant the
    # rightful owner's own session could resolve to the other row, fail
    # the ownership check, and look "not found" to every marker helper
    # that routes through here. Matching by userId makes the lookup
    # deterministic even where a fork already exists in the table.
    for item in items:
        if item.get('userId') == user_id:
            return _convert_decimal_to_float(item)

    logger.warning(f"Session {session_id} belongs to different user")
    return None


def _get_session_by_gsi_sync(session_id: str, user_id: str, table) -> Optional[dict]:
    """``_get_session_by_gsi`` for a caller off the event loop (``soft_delete.soft_delete_session_row``).

    Blocking (one Query). Same lookup and the same row choice; errors raise
    rather than read as "not found", so a delete never mistakes an outage for
    a missing row.
    """
    from boto3.dynamodb.conditions import Key

    response = table.query(
        IndexName='SessionLookupIndex',
        KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}') & Key('GSI_SK').eq('META')
    )
    return _owned_session_row(response.get('Items', []), session_id, user_id)


async def _get_session_by_gsi(session_id: str, user_id: str, table) -> Optional[dict]:
    """
    Get session record using GSI (SessionLookupIndex)

    This allows looking up a session by ID without knowing its SK (which contains timestamp).

    Args:
        session_id: Session identifier
        user_id: User identifier (for ownership verification)
        table: DynamoDB table resource

    Returns:
        Raw DynamoDB item dict if found, None otherwise
    """
    try:
        from boto3.dynamodb.conditions import Key

        response = table.query(
            IndexName='SessionLookupIndex',
            KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}') & Key('GSI_SK').eq('META')
        )

        return _owned_session_row(response.get('Items', []), session_id, user_id)

    except Exception as e:
        # JUSTIFICATION: GSI lookup is a fallback mechanism for finding sessions.
        # If the GSI doesn't exist yet (during initial deployment) or the query fails,
        # we gracefully return None and let the caller handle it. This is not a critical
        # failure - the session might not exist, or we're in a transitional state.
        logger.debug(f"GSI lookup failed (may not exist yet): {e}")
        return None


def _row_is_deleted(row: Dict[str, Any]) -> bool:
    """Whether a raw session row is soft-deleted (either marker counts)."""
    return row.get('deleted') is True or row.get('status') == 'deleted'


async def session_is_deleted(session_id: str, user_id: str) -> bool:
    """Whether the user's session row exists and is soft-deleted (#1764).

    For writers that run after a turn has started: the user can delete the
    conversation while it streams, and nothing should be written for it after
    that. A missing row or a failed lookup reads as not deleted, so callers
    carry on as they did before this check existed.
    """
    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        return False
    try:
        row = await _get_session_by_gsi(session_id, user_id, get_dynamodb_table(table_name))
    except Exception:
        logger.warning("session_is_deleted: lookup failed for %s", session_id, exc_info=True)
        return False
    return row is not None and _row_is_deleted(row)




async def _bump_session_aggregates(
    session_id: str,
    user_id: str,
    message_metadata: MessageMetadata,
    table,
    cache_observability: Optional[Dict[str, Any]] = None,
) -> None:
    """Atomically update the session row's denormalized cost + context fields.

    Powers the session-cost badge above the chat composer. Single
    ``update_item`` call:

      - ``ADD totalCost :c``  — concurrent-safe across overlapping turns.
      - ``ADD totalCacheReadTokens / totalCacheWriteTokens / avoidableMissCount
        / partialMissCount / wastedUsd / partialMissUsd`` — per-session
        cache-efficiency rollups so lists and admin views can show a
        cache-efficiency ratio without scanning the session's cost rows.
        ``partialMissUsd`` is a *subset* of ``wastedUsd``, never a deduction:
        the totals carry every wasted dollar and the split says which failure
        shape produced them.
      - ``SET lastContextTokens :t, contextWindow :w`` — last-write-wins,
        which is the right behavior for "most recent turn."

    The update returns the bumped counters (``ReturnValues="UPDATED_NEW"``),
    which is the only place the session's *running* partial-miss waste is
    known — that running total is what the session-accumulation alarm reads
    (``SessionPartialMissUsd``). A fleet-wide sum cannot see one conversation
    quietly spending a user's month at $0.43 a turn.

    The session row's SK encodes ``lastMessageAt`` so we don't know it
    directly; query the ``SessionLookupIndex`` GSI once to find it. Any
    failure is swallowed — drift is repaired on the next metadata read by
    ``_backfill_session_aggregates``.
    """
    try:
        cost_value = _coerce_cost_total(message_metadata.cost)
        token_usage = message_metadata.token_usage
        # `input_tokens` from Bedrock is the *uncached* portion only — the
        # cached prefix lives in `cache_read_input_tokens` and newly-cached
        # tokens in `cache_write_input_tokens`. Sum all three so the badge
        # reflects true context-window occupancy.
        if token_usage:
            input_tokens = (
                (token_usage.input_tokens or 0)
                + (token_usage.cache_read_input_tokens or 0)
                + (token_usage.cache_write_input_tokens or 0)
            )
        else:
            input_tokens = 0
        context_window = getattr(message_metadata, "context_window", None)
        # context_window may be tucked under model_extra (since
        # MessageMetadata uses extra="allow") or absent entirely.
        if context_window is None and isinstance(getattr(message_metadata, "model_extra", None), dict):
            context_window = message_metadata.model_extra.get("contextWindow") \
                or message_metadata.model_extra.get("context_window")

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.debug("bump_session_aggregates: session %s not found, skipping", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            return

        values: Dict[str, Any] = {":c": Decimal(str(cost_value))}
        update_parts_set: List[str] = []
        update_parts_remove: List[str] = []
        # A call that is not a turn (``callKind``, e.g. a handoff brief) reads the history plus
        # its own instruction, so its input is not the conversation's context size. It adds to
        # the cost and cache rollups, and leaves the context meter to the turns.
        if not _call_kind(message_metadata):
            update_parts_set.append("lastContextTokens = :t")
            values[":t"] = int(input_tokens)
            if context_window:
                update_parts_set.append("contextWindow = :w")
                values[":w"] = int(context_window)
            # The model's long-context pricing line, last-write-wins beside the
            # window, so a reloaded conversation's meter names it too. A turn on
            # a model with no line removes it, so a switch away from Haiku 5.5
            # never leaves its 100K on the row.
            extra = getattr(message_metadata, "model_extra", None)
            threshold = extra.get("longContextThreshold") if isinstance(extra, dict) else None
            if isinstance(threshold, int) and threshold > 0:
                update_parts_set.append("longContextThreshold = :lct")
                values[":lct"] = threshold
            elif context_window:
                update_parts_remove.append("longContextThreshold")

        # Per-session cache-efficiency rollups (next to totalCost). Zero
        # deltas are added unconditionally so the attributes exist (as 0)
        # from the session's first call — simpler consumers, no sparse-field
        # handling.
        cache_read = token_usage.cache_read_input_tokens or 0 if token_usage else 0
        cache_write = token_usage.cache_write_input_tokens or 0 if token_usage else 0
        observability = cache_observability or {}
        is_avoidable_miss = observability.get("cacheStatus") == "miss_avoidable"
        is_partial_miss = observability.get("cacheStatus") == "partial_miss"
        wasted_usd = observability.get("wastedUsd") or 0.0
        wasted_decimal = Decimal(str(_coerce_cost_total(wasted_usd)))

        update_parts_add = [
            "totalCost :c",
            "totalCacheReadTokens :cacheRead",
            "totalCacheWriteTokens :cacheWrite",
            "avoidableMissCount :avoidableMiss",
            "partialMissCount :partialMiss",
            "wastedUsd :wasted",
            "partialMissUsd :partialWasted",
        ]
        values[":cacheRead"] = int(cache_read)
        values[":cacheWrite"] = int(cache_write)
        values[":avoidableMiss"] = 1 if is_avoidable_miss else 0
        values[":partialMiss"] = 1 if is_partial_miss else 0
        # wastedUsd comes from our own compute_wasted_usd (finite, rounded),
        # but coerce defensively — a bad value must not break the bump.
        values[":wasted"] = wasted_decimal
        # A split of :wasted, not a deduction from it.
        values[":partialWasted"] = wasted_decimal if is_partial_miss else Decimal("0")

        # Content-free behavioral rollups for the admin session profile: how
        # many tool calls this session has made and how many failed, summed
        # from the per-call census the coordinator attached as `toolCalls`.
        # Only written while the census is on — an absent attribute is what
        # lets the profile say "not tracked" instead of an honest-looking 0.
        from apis.shared.feature_flags import cost_diagnostics_enabled

        if cost_diagnostics_enabled():
            tool_calls_total, tool_errors_total = _tool_census_totals(message_metadata)
            update_parts_add.append("toolCallCount :toolCalls")
            update_parts_add.append("toolErrorCount :toolErrors")
            values[":toolCalls"] = tool_calls_total
            values[":toolErrors"] = tool_errors_total
            # Compaction decisions, counted per kind from the call's
            # `compactionEvents` ledger. `checkpoint` is deliberately not
            # here — `_save_compaction_state(record_event=True)` already
            # bumps `compactionCount` for it, and two counters for one event
            # would disagree under concurrency.
            for kind, attr in _COMPACTION_EVENT_COUNTERS.items():
                update_parts_add.append(f"{attr} :{attr}")
                values[f":{attr}"] = _compaction_event_count(message_metadata, kind)
            # Document lifecycle rollups (docs/specs/document-context-offload.md
            # §6.1): how many calls ran with the full document inline vs. a
            # digest only, and how much document_read pulled back. Written
            # as 0 while the diagnostics are on, like the counters above.
            for attr, value in _document_rollups(message_metadata).items():
                update_parts_add.append(f"{attr} :{attr}")
                values[f":{attr}"] = value

        update_expression = "ADD " + ", ".join(update_parts_add)
        if update_parts_set:
            update_expression += " SET " + ", ".join(update_parts_set)
        if update_parts_remove:
            update_expression += " REMOVE " + ", ".join(update_parts_remove)

        response = table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression=update_expression,
            ExpressionAttributeValues=values,
            ReturnValues="UPDATED_NEW",
        )
        logger.debug(
            "bumped session aggregates for %s: +$%.6f, lastContextTokens=%d",
            session_id, cost_value, input_tokens,
        )

        _emit_session_cache_rollup_metrics(session_id, response)
    except Exception as e:
        # Non-fatal — lazy backfill compensates on next read.
        logger.debug("bump_session_aggregates failed (will be backfilled on read): %s", e)


def _call_kind(message_metadata: Any) -> Optional[str]:
    """The ``callKind`` extra on a cost row's metadata: set on a call that is not a turn."""
    extra = getattr(message_metadata, "model_extra", None)
    return extra.get("callKind") if isinstance(extra, dict) else None


#: Session-row counter per compaction event kind (see
#: ``TurnBasedSessionManager.record_compaction_event``). Written as 0 while
#: the diagnostics are on so the attribute exists from the first call.
_COMPACTION_EVENT_COUNTERS = {
    "applied": "compactionAppliedCount",
    "forced": "compactionForcedCount",
    "floor_unreachable": "compactionFloorUnreachableCount",
}


#: Session-row counters derived from a call's document fields. ``fullDocumentCalls``
#: and ``digestOnlyCalls`` are the digest-vs-full turn shares; the two
#: ``documentRead*`` counters sum the call's ``documentReads`` ledger entry.
DOCUMENT_ROLLUP_ATTRS = ("fullDocumentCalls", "digestOnlyCalls", "documentReadCalls", "documentReadPages")


def _document_rollups(message_metadata: Any) -> Dict[str, int]:
    """``{attr: delta}`` for every ``DOCUMENT_ROLLUP_ATTRS`` entry, from the
    call's ``hasDocuments`` / ``documentDigests`` / ``documentReads`` extras.
    Absent or malformed fields count as zero — the bump must never fail."""
    extra = getattr(message_metadata, "model_extra", None)
    extra = extra if isinstance(extra, dict) else {}
    has_documents = bool(extra.get("hasDocuments"))
    try:
        digests = int(extra.get("documentDigests") or 0)
    except (TypeError, ValueError):
        digests = 0
    reads = extra.get("documentReads")
    reads = reads if isinstance(reads, dict) else {}

    def _int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "fullDocumentCalls": 1 if has_documents else 0,
        "digestOnlyCalls": 1 if (digests > 0 and not has_documents) else 0,
        "documentReadCalls": _int(reads.get("calls")),
        "documentReadPages": _int(reads.get("pages")),
    }


def _compaction_event_count(message_metadata: Any, kind: str) -> int:
    """How many events of ``kind`` the call's ``compactionEvents`` extra carries.

    Malformed entries count as zero rather than raising — the aggregate bump
    must never fail on them.
    """
    extra = getattr(message_metadata, "model_extra", None)
    events = extra.get("compactionEvents") if isinstance(extra, dict) else None
    if not isinstance(events, list):
        return 0
    return sum(1 for e in events if isinstance(e, dict) and e.get("kind") == kind)


def _tool_census_totals(message_metadata: Any) -> tuple[int, int]:
    """``(calls, errors)`` summed over the call's ``toolCalls`` extra field.

    The field is ``{tool_name: {"calls": n, "errors": e}}`` when the
    coordinator attached one, and absent otherwise; malformed entries count as
    zero rather than raising — the aggregate bump must never fail on it.
    """
    extra = getattr(message_metadata, "model_extra", None)
    tool_calls = extra.get("toolCalls") if isinstance(extra, dict) else None
    if not isinstance(tool_calls, dict):
        return 0, 0
    calls = errors = 0
    for entry in tool_calls.values():
        if not isinstance(entry, dict):
            continue
        try:
            calls += int(entry.get("calls") or 0)
            errors += int(entry.get("errors") or 0)
        except (TypeError, ValueError):
            continue
    return calls, errors


def _emit_session_cache_rollup_metrics(
    session_id: str,
    update_response: Optional[Dict[str, Any]],
) -> None:
    """Emit the session's running partial-miss waste. Never raises.

    Reads the ``UPDATED_NEW`` attributes the rollup bump just returned, so no
    extra DynamoDB call. Silent when the session has no partial-miss waste —
    which is almost every session, and a metric that is 99% zeros makes the
    ``Maximum``-statistic alarm read as noise.
    """
    try:
        from apis.shared.observability import (
            emit_session_cache_rollup,
            prompt_cache_observability_enabled,
        )

        if not prompt_cache_observability_enabled():
            return

        attributes = (update_response or {}).get("Attributes") or {}
        partial_usd = float(attributes.get("partialMissUsd") or 0)
        if partial_usd <= 0:
            return

        emit_session_cache_rollup(
            session_id=session_id,
            partial_miss_usd=partial_usd,
            partial_miss_count=int(attributes.get("partialMissCount") or 0),
        )
    except Exception as e:  # noqa: BLE001 - metrics must never break the write path
        logger.debug("Session cache rollup emission skipped: %s", e)


async def _backfill_session_aggregates(
    session_id: str,
    user_id: str,
    session_item: Dict[str, Any],
    table,
) -> None:
    """One-shot backfill for legacy sessions missing denormalized aggregates.

    Queries the ``SessionLookupIndex`` GSI for all ``C#`` cost records for
    this session, sums their cost, and writes the totals back to the
    session row. Mutates ``session_item`` in place so the caller's current
    request sees the values. After this runs, subsequent reads are O(1).

    Called from ``_get_session_metadata_cloud`` only when ``totalCost`` is
    missing, so it executes at most once per legacy session.
    """
    try:
        from boto3.dynamodb.conditions import Key

        sk = session_item.get("SK")
        if not sk:
            return

        # Sum cost across all C# records for this session.
        total_cost = 0.0
        last_context_tokens: Optional[int] = None
        last_timestamp: Optional[str] = None

        last_evaluated_key = None
        while True:
            query_kwargs = {
                "IndexName": "SessionLookupIndex",
                "KeyConditionExpression": (
                    Key("GSI_PK").eq(f"SESSION#{session_id}")
                    & Key("GSI_SK").begins_with("C#")
                ),
            }
            if last_evaluated_key:
                query_kwargs["ExclusiveStartKey"] = last_evaluated_key

            response = table.query(**query_kwargs)
            for rec in response.get("Items", []):
                rec_float = _convert_decimal_to_float(rec)
                if rec_float.get("userId") != user_id:
                    continue
                cost_raw = rec_float.get("cost")
                total_cost += _coerce_cost_total(cost_raw)

                # Pick up the most recent turn's context tokens. `inputTokens`
                # alone is the uncached delta; sum with cache reads/writes to
                # match true context-window occupancy.
                token_usage = rec_float.get("tokenUsage") or {}
                ts = rec_float.get("timestamp")
                if ts and not rec_float.get("callKind") and (last_timestamp is None or ts > last_timestamp):
                    last_timestamp = ts
                    last_context_tokens = int(
                        (token_usage.get("inputTokens") or 0)
                        + (token_usage.get("cacheReadInputTokens") or 0)
                        + (token_usage.get("cacheWriteInputTokens") or 0)
                    )

            last_evaluated_key = response.get("LastEvaluatedKey")
            if not last_evaluated_key:
                break

        # Write back to the session row (in place + persisted).
        session_item["totalCost"] = total_cost
        if last_context_tokens is not None:
            session_item["lastContextTokens"] = last_context_tokens

        update_parts = ["totalCost = :c"]
        values: Dict[str, Any] = {":c": Decimal(str(total_cost))}
        if last_context_tokens is not None:
            update_parts.append("lastContextTokens = :t")
            values[":t"] = int(last_context_tokens)

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET " + ", ".join(update_parts),
            ExpressionAttributeValues=values,
        )
        logger.info(
            "Backfilled session aggregates for %s: totalCost=$%.6f, lastContextTokens=%s",
            session_id, total_cost, last_context_tokens,
        )
    except Exception as e:
        # Non-fatal — frontend just sees the un-aggregated state, badge
        # stays hidden, and we'll try again on the next read.
        logger.warning("backfill_session_aggregates failed for %s: %s", session_id, e)


def set_session_spawned_from(
    session_id: str,
    user_id: str,
    source_session_id: str,
    handoff_id: str,
    run_id: Optional[str] = None,
    run_steps: Optional[int] = None,
    *,
    pinned_agent_version: Optional[int] = None,
) -> bool:
    """Record on a handoff's target conversation where it came from (handoffs spec §4.2).

    ``spawnedFrom: {sessionId, handoffId}`` on the target's ``META`` row. It is how every later
    turn of the target finds the source's ``HANDOFF#`` row to keep its status current, from the
    B1 snapshot, with no extra read. A field-level ``SET`` on the static SK, so the full-row
    writes elsewhere (which only ``SET`` their own fields) never remove it. Synchronous: callers
    run it in a worker thread, after the first token. Returns False when the row is missing.

    A workflow run's step also gets ``runId`` (workflow-runs spec §19 PR-W.4c), in this same
    write, so the session list can nest the step under its source with no read of its own, and
    ``runSteps``, the run's kept step count, so the sidebar can tell a finished run from one with a
    step still to start (§20.4).

    A pinned step (workflow-designer §23.3) also gets ``pinnedAgentVersion``, top level, in this
    same write: the Agent version every later turn of the step conversation runs, read from the row
    those turns already read. Top level rather than inside ``spawnedFrom`` so settling the handoff
    (``settle_session_spawned_from``) can never touch it.
    """
    from botocore.exceptions import ClientError

    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        return False
    spawned: Dict[str, Any] = {"sessionId": source_session_id, "handoffId": handoff_id}
    if run_id:
        spawned["runId"] = run_id
        if run_steps and run_steps > 0:
            spawned["runSteps"] = run_steps
    update = "SET spawnedFrom = :sf"
    values: Dict[str, Any] = {":sf": spawned}
    if pinned_agent_version is not None and pinned_agent_version >= 1:
        update += ", pinnedAgentVersion = :pv"
        values[":pv"] = int(pinned_agent_version)
    try:
        get_dynamodb_table(table_name).update_item(
            Key={"PK": f"USER#{user_id}", "SK": _static_session_sk(session_id)},
            UpdateExpression=update,
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues=values,
        )
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def settle_session_spawned_from(session_id: str, user_id: str) -> None:
    """Mark a target's ``spawnedFrom`` settled: its handoff is done and stops following its turns.

    Without it, every later turn of a finished handoff's target would make a status write that the
    row refuses (``done`` is frozen). The link itself stays; Phase 2 reads it. So does a pinned
    step's ``pinnedAgentVersion`` (workflow-designer §23.3): the step conversation keeps running its
    version after the handoff settles.
    """
    from botocore.exceptions import ClientError

    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        return
    try:
        get_dynamodb_table(table_name).update_item(
            Key={"PK": f"USER#{user_id}", "SK": _static_session_sk(session_id)},
            UpdateExpression="SET spawnedFrom.settled = :t",
            ConditionExpression="attribute_exists(spawnedFrom)",
            ExpressionAttributeValues={":t": True},
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


async def get_session_compaction(session_id: str, user_id: str) -> Tuple[int, Optional[str]]:
    """The applied compaction checkpoint and its summary for a session, or ``(0, None)``.

    ``SessionMetadata`` deliberately carries only ``totalSummarizedTurns`` from
    the nested ``compaction`` map. A handoff's excerpt needs the applied
    checkpoint (an absolute message index) and the summary that stands in for
    the messages before it, which is what the conversation's own model sees.
    A pending, not yet applied, cut is ignored for the same reason.
    """
    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        return 0, None
    item = await _get_session_by_gsi(session_id, user_id, get_dynamodb_table(table_name))
    compaction = (item or {}).get("compaction")
    if not isinstance(compaction, dict):
        return 0, None
    summary = compaction.get("summary")
    return int(compaction.get("checkpoint") or 0), summary if isinstance(summary, str) else None


async def get_session_rewind(session_id: str, user_id: str) -> RewindState:
    """The session's rewind state, or the never-rewound default.

    Read from the same static row as ``compaction``. Unconfigured tables and
    read failures return the default, which shows every message: the same view
    a session had before rewind existed.
    """
    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        return RewindState()
    item = await _get_session_by_gsi(session_id, user_id, get_dynamodb_table(table_name))
    return RewindState.from_row(item)


async def get_session_metadata(session_id: str, user_id: str) -> Optional[SessionMetadata]:
    """
    Retrieve session metadata

    Args:
        session_id: Session identifier
        user_id: User identifier

    Returns:
        SessionMetadata object if found, None otherwise
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    return await _get_session_metadata_cloud(
        session_id=session_id,
        user_id=user_id,
        table_name=sessions_metadata_table
    )


async def session_exists_for_other_user(session_id: str, current_user_id: str) -> bool:
    """Return True if a session metadata row exists for *session_id* but is
    owned by a user other than *current_user_id*.

    Used by routes that mutate session-keyed records (e.g. PUT
    /sessions/{session_id}/metadata) to refuse writes that would create a
    second metadata row for the same session id under a different user
    partition. The storage layer's ``_get_session_by_gsi`` already
    declines to return rows that don't match the caller's user, so
    callers can't tell the difference between "doesn't exist" and
    "exists, not yours" — this helper closes that gap.

    The function looks at the SessionLookupIndex GSI directly and
    inspects the raw record's ``userId`` attribute; it deliberately does
    not reuse ``_get_session_by_gsi`` because that helper filters on
    ownership and returns None in both cases.

    Returns False if the GSI is unavailable, no row exists, or the row
    is owned by the current user.
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    try:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = get_dynamodb_table(sessions_metadata_table)

        response = table.query(
            IndexName='SessionLookupIndex',
            KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}')
            & Key('GSI_SK').eq('META'),
        )
        items = response.get('Items', [])
        if not items:
            return False
        # The GSI is keyed by session_id+'META', so at most one row should
        # ever land here under healthy data. Defensively check every row.
        for item in items:
            owner = item.get('userId')
            if owner and owner != current_user_id:
                return True
        return False
    except Exception as exc:
        # Failing closed (returning True) would block legitimate writes
        # whenever the GSI is unavailable; failing open is the same risk
        # window the existing GET path already accepts. Log loudly.
        logger.warning(
            "session_exists_for_other_user: GSI lookup failed for %s: %s",
            session_id,
            exc,
        )
        return False


async def get_all_message_metadata(session_id: str, user_id: str) -> Dict[str, Any]:
    """
    Retrieve all message metadata for a session.

    Queries the DynamoDB table for all records matching the session_id prefix
    in the sort key.

    Returns:
        Dictionary mapping message_id (str) to metadata dict
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    return await _get_all_message_metadata_cloud(session_id, user_id, sessions_metadata_table)


async def _get_all_message_metadata_cloud(session_id: str, user_id: str, table_name: str) -> Dict[str, Any]:
    """
    Retrieve all message metadata (cost records + display text) for a session from DynamoDB

    Uses the SessionLookupIndex GSI to query records by session ID.
    Cost records have SK pattern: C#{timestamp}#{uuid}, GSI_SK: C#{timestamp}
    Display text records have SK pattern: D#{session_id}#{message_id}, GSI_SK: D#{message_id}

    Args:
        session_id: Session identifier
        user_id: User identifier
        table_name: DynamoDB table name

    Returns:
        Dictionary mapping message_id (str) to metadata dict
    """
    try:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = get_dynamodb_table(table_name)

        logger.info(f"🔍 Querying cost records via GSI for session {session_id}")

        # Query cost records (C#) and display text records (D#) in parallel
        cost_response = table.query(
            IndexName='SessionLookupIndex',
            KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}') & Key('GSI_SK').begins_with('C#')
        )
        display_response = table.query(
            IndexName='SessionLookupIndex',
            KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}') & Key('GSI_SK').begins_with('D#')
        )

        items = cost_response.get("Items", [])
        display_items = display_response.get("Items", [])
        metadata_index = {}

        logger.info(f"📦 DynamoDB returned {len(items)} cost record items, {len(display_items)} display text items")

        for item in items:
            # Verify user ownership
            if item.get('userId') != user_id:
                logger.warning(f"Cost record belongs to different user, skipping")
                continue

            # Convert Decimal to float
            item_float = _convert_decimal_to_float(item)

            # Extract message_id as integer (DynamoDB returns Decimal, convert to int then str)
            # Must convert to int first to avoid "0.0" -> "0" mismatch
            message_id_raw = item_float.get("messageId")
            if message_id_raw is None:
                # A call that produced no message (a handoff brief): nothing to join it to.
                continue
            message_id = str(int(message_id_raw)) if isinstance(message_id_raw, (int, float)) else str(message_id_raw)

            logger.debug(f"Processing cost record for message_id={message_id}, SK={item_float.get('SK')}")

            # Remove DynamoDB-specific keys and top-level fields not needed in metadata dict
            for key in ["PK", "SK", "GSI_PK", "GSI_SK", "ttl", "userId", "sessionId", "messageId", "timestamp"]:
                item_float.pop(key, None)

            metadata_index[message_id] = item_float

        logger.info(f"📂 Retrieved {len(metadata_index)} cost records from DynamoDB")

        # Merge displayText from D# records into metadata index
        for item in display_items:
            if item.get('userId') != user_id:
                continue
            item_float = _convert_decimal_to_float(item)
            message_id_raw = item_float.get("messageId")
            message_id = str(int(message_id_raw)) if isinstance(message_id_raw, (int, float)) else str(message_id_raw)
            display_text = item_float.get("displayText")
            if display_text:
                if message_id in metadata_index:
                    metadata_index[message_id]["displayText"] = display_text
                else:
                    metadata_index[message_id] = {"displayText": display_text}
                logger.debug(f"🔗 Merged displayText for user message {message_id}")

        # Merge this user's thumbs (F# rows) so a reload restores the SPA's
        # pressed state. Skipped while the feature is off — the rows stay.
        from apis.shared.feature_flags import response_feedback_enabled

        if response_feedback_enabled():
            from .feedback import query_session_feedback

            try:
                for message_id, feedback in query_session_feedback(table, session_id, user_id).items():
                    entry = metadata_index.setdefault(message_id, {})
                    entry["feedback"] = feedback.model_dump(by_alias=True, exclude_none=True)
            except Exception as e:  # noqa: BLE001 - feedback is a UI enhancement, never block history
                logger.warning(f"Failed to merge message feedback: {e}")

        logger.info(f"📋 Metadata keys: {sorted(metadata_index.keys())}")
        return metadata_index

    except Exception as e:
        logger.error(f"Failed to query message metadata from DynamoDB: {e}", exc_info=True)
        return {}


async def _get_session_metadata_cloud(
    session_id: str,
    user_id: str,
    table_name: str
) -> Optional[SessionMetadata]:
    """
    Retrieve session metadata from DynamoDB using GSI

    With the new SK pattern (S#ACTIVE#{last_message_at}#{session_id}), we can't
    use get_item directly because we don't know the last_message_at timestamp.
    Instead, we use the SessionLookupIndex GSI for direct session lookup by ID.

    Args:
        session_id: Session identifier
        user_id: User identifier
        table_name: DynamoDB table name

    Returns:
        SessionMetadata object if found, None otherwise

    Schema:
        GSI: SessionLookupIndex
            GSI_PK: SESSION#{session_id}
            GSI_SK: META

    This allows looking up sessions by ID without knowing the timestamp.
    """
    try:
        import boto3
        from boto3.dynamodb.conditions import Key

        table = get_dynamodb_table(table_name)

        # Use GSI for session lookup by ID
        response = table.query(
            IndexName='SessionLookupIndex',
            KeyConditionExpression=Key('GSI_PK').eq(f'SESSION#{session_id}') & Key('GSI_SK').eq('META')
        )

        items = response.get('Items', [])
        if not items:
            logger.info(f"Session metadata not found in DynamoDB: {session_id}")
            return None

        # Match on userId across every row rather than trusting items[0] — see
        # the same scan in `_get_session_by_gsi` for why a session id can have
        # more than one META row, and why picking the wrong one costs the
        # rightful owner their own session.
        item = next((i for i in items if i.get('userId') == user_id), None)
        if item is None:
            logger.warning(f"Session {session_id} belongs to different user")
            return None

        # Convert Decimal to float for JSON serialization
        item = _convert_decimal_to_float(item)

        # Lazy backfill of session-cost-badge aggregates for legacy
        # sessions that pre-date write-time aggregation. One-shot per
        # session — subsequent reads see the denormalized values directly.
        if "totalCost" not in item:
            await _backfill_session_aggregates(
                session_id=session_id,
                user_id=user_id,
                session_item=item,
                table=table,
            )

        # Remove DynamoDB keys before validation
        for key in ('PK', 'SK', 'GSI_PK', 'GSI_SK', *_RECENCY_KEY_ATTRS, *_PIN_KEY_ATTRS):
            item.pop(key, None)

        # Dedupe pending interrupts at the storage boundary so list_append
        # re-emits don't surface as duplicate consent prompts.
        if "pendingInterrupts" in item:
            item["pendingInterrupts"] = _dedupe_interrupt_dicts(item["pendingInterrupts"])

        # Lift the running compaction-summary turn count out of the nested
        # `compaction` map so it shows up as a top-level field on the
        # response model. Older sessions without compaction state simply
        # leave the field unset.
        compaction_data = item.get("compaction")
        if isinstance(compaction_data, dict):
            total = compaction_data.get("totalSummarizedTurns")
            if total is not None:
                item["totalSummarizedTurns"] = int(total)

        return SessionMetadata.model_validate(item)

    except Exception as e:
        logger.error(f"Failed to retrieve session metadata from DynamoDB: {e}", exc_info=True)
        return None



def _apply_pagination(
    sessions: list[SessionMetadata],
    limit: Optional[int] = None,
    next_token: Optional[str] = None
) -> Tuple[list[SessionMetadata], Optional[str]]:
    """
    Apply pagination to a list of sessions
    
    Args:
        sessions: List of sessions (should be sorted by last_message_at descending)
        limit: Maximum number of sessions to return
        next_token: Pagination token (base64-encoded last_message_at timestamp to start from)
    
    Returns:
        Tuple of (paginated sessions, next_token if more sessions exist)
    """
    start_index = 0
    
    # Decode next_token if provided (it's a base64-encoded last_message_at timestamp)
    if next_token:
        try:
            decoded = base64.b64decode(next_token).decode('utf-8')
            # Find the index of the first session with last_message_at < decoded timestamp
            # This skips all sessions with the same timestamp as the token (to avoid duplicates)
            for idx, session in enumerate(sessions):
                if session.last_message_at < decoded:
                    start_index = idx
                    break
            else:
                # If no session found with timestamp < decoded, we've reached the end
                start_index = len(sessions)
        except Exception as e:
            # JUSTIFICATION: Invalid pagination tokens should not break the request.
            # We fall back to starting from the beginning, which is a reasonable default.
            # This handles cases where tokens are corrupted, expired, or malformed.
            logger.warning(f"Invalid next_token: {e}, starting from beginning")
            start_index = 0
    
    # Apply start index
    paginated_sessions = sessions[start_index:]
    
    # Apply limit
    if limit and limit > 0:
        paginated_sessions = paginated_sessions[:limit]
        # Check if there are more sessions
        if start_index + limit < len(sessions):
            # Use the last_message_at of the last session in this page as the next token
            last_session = paginated_sessions[-1]
            next_token = base64.b64encode(last_session.last_message_at.encode('utf-8')).decode('utf-8')
        else:
            next_token = None
    else:
        next_token = None
    
    return paginated_sessions, next_token


async def list_user_sessions(
    user_id: str,
    limit: Optional[int] = None,
    next_token: Optional[str] = None
) -> Tuple[list[SessionMetadata], Optional[str]]:
    """
    List sessions for a user with pagination support

    Args:
        user_id: User identifier
        limit: Maximum number of sessions to return (optional)
        next_token: Pagination token for retrieving next page (optional)

    Returns:
        Tuple of (list of SessionMetadata objects, next_token if more sessions exist)
        Sessions are sorted by last_message_at descending (most recent first)
    """
    sessions_metadata_table = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not sessions_metadata_table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")

    return await _list_user_sessions_cloud(
        user_id=user_id,
        table_name=sessions_metadata_table,
        limit=limit,
        next_token=next_token
    )


def is_watch_run_row(item: Mapping[str, Any]) -> bool:
    """Whether a session row is a quiet watcher's run (docs/specs/quiet-watcher.md).

    A watch run is the only conversation that is both headless and incognito: the
    scheduled-runs worker starts every watch run with ``incognito=True`` and no other
    headless run asks for it, while a user's own incognito chat never has a headless
    id. Both facts are on every row a watch run ever wrote, so no backfill is needed.
    """
    prefs = item.get("preferences")
    return (
        is_headless_session(str(item.get("sessionId") or ""))
        and isinstance(prefs, Mapping)
        and prefs.get("incognito") is True
    )


def _item_to_session_metadata(item: Dict[str, Any]) -> Optional[SessionMetadata]:
    """Parse one DynamoDB item into SessionMetadata, or None if it should be skipped.

    Skips preview sessions and ghost/corrupt rows (the latter logged). Shared by
    both source queries in the transitional union read.
    """
    try:
        item = _convert_decimal_to_float(item)
        for key in ('PK', 'SK', 'GSI_PK', 'GSI_SK', *_RECENCY_KEY_ATTRS, *_PIN_KEY_ATTRS):
            item.pop(key, None)

        # Skip preview sessions - they should not appear in user's session list
        if is_preview_session(item.get('sessionId', '')):
            return None

        # A run that posted into a standing thread is reached from its post, not the
        # sidebar (chief-of-staff-thread.md §4.3 step 5). Gated by the flag, so a
        # deployment that turns threads off sees those runs listed again.
        if item.get('threadRun') and standing_threads_enabled():
            return None

        # Every quiet watcher run is left out too, threaded or not: it is reached from the
        # bell's inbox row or the schedule's run history, never the sidebar.
        if is_watch_run_row(item):
            return None

        if "pendingInterrupts" in item:
            item["pendingInterrupts"] = _dedupe_interrupt_dicts(item["pendingInterrupts"])

        return SessionMetadata.model_validate(item)
    except Exception as e:
        # JUSTIFICATION: When listing sessions from DynamoDB, individual session parsing
        # failures should not break the entire list operation. We skip corrupted sessions
        # and continue processing others. This provides better UX than failing completely.
        logger.warning(f"Failed to parse session item: {e}")
        return None


def _collect_valid_sessions(table, query_params: Dict[str, Any], want: Optional[int]) -> list[SessionMetadata]:
    """Query one source, following LastEvaluatedKey until ``want`` valid rows collected.

    DynamoDB ``Limit`` caps items *evaluated*, not *returned* after we drop previews
    and ghosts, so we page until the partition is exhausted or ``want`` rows are in
    hand. ``want`` is ``limit + 1`` at the call site — the extra row is the sentinel
    that tells the merge whether another page exists.
    """
    results: list[SessionMetadata] = []
    params = dict(query_params)
    while True:
        response = table.query(**params)
        for item in response['Items']:
            metadata = _item_to_session_metadata(item)
            if metadata is None:
                continue
            results.append(metadata)
            if want and len(results) >= want:
                return results
        lek = response.get('LastEvaluatedKey')
        if not lek:
            return results
        params['ExclusiveStartKey'] = lek


def _decode_list_cursor(next_token: Optional[str]) -> Optional[Tuple[str, str]]:
    """Decode a session-list cursor into ``(last_message_at, session_id)``.

    Tolerant: an undecodable or legacy-format token (the pre-migration
    ``base64(json(LastEvaluatedKey))``) falls back to no-cursor (first page) rather
    than erroring — a harmless page reset across the migration deploy boundary.
    """
    if not next_token:
        return None
    try:
        obj = json.loads(base64.b64decode(next_token).decode('utf-8'))
        if isinstance(obj, dict) and 'la' in obj:
            return (obj['la'], obj.get('sid', ''))
    except Exception as e:
        logger.warning(f"Invalid next_token: {e}, starting from beginning")
    return None


def _encode_list_cursor(session: SessionMetadata) -> str:
    """Encode the merge cursor from the last returned session (value-based, not key-based)."""
    payload = {'la': session.last_message_at, 'sid': session.session_id}
    return base64.b64encode(json.dumps(payload).encode('utf-8')).decode('utf-8')


# --- Issue #175 Phase 3: contract the dual-scheme read once migration completes ---
_MIGRATION_MARKER_PK = "MIGRATION#session-sk"
_MIGRATION_MARKER_SK = "STATE"
# Memoised once observed True. The marker only ever goes unset -> set (the Phase 2
# backfill sets it after confirming zero legacy rows), never back, so caching a True
# result per-process is safe. A False/absent result is NOT cached, so a container
# that started before the backfill picks up the flip on a later list call.
_migration_complete_cache = False


def _is_session_migration_complete(table) -> bool:
    """True once the Phase 2 backfill has set the migration-complete marker.

    Gates ``list_user_sessions`` from the dual-scheme union down to a GSI-only read.
    Fails open (returns False -> keep dual-read) on any error, and stays in dual-read
    for downstream/forked deployments that haven't run the backfill — so removing the
    legacy branch here can never blank the sidebar on un-migrated data.
    """
    global _migration_complete_cache
    if _migration_complete_cache:
        return True
    try:
        resp = table.get_item(Key={"PK": _MIGRATION_MARKER_PK, "SK": _MIGRATION_MARKER_SK})
        if (resp.get("Item") or {}).get("complete"):
            _migration_complete_cache = True
            return True
    except Exception as e:
        logger.debug("migration marker check failed (staying in dual-read): %s", e)
    return False


async def _list_user_sessions_cloud(
    user_id: str,
    table_name: str,
    limit: Optional[int] = None,
    next_token: Optional[str] = None
) -> Tuple[list[SessionMetadata], Optional[str]]:
    """
    List active sessions for a user from DynamoDB — transitional dual-scheme read.

    Issue #175 Phase 1a (expand read): reads the UNION of two disjoint sources so a
    session is visible whether or not its base sort key has been migrated to the
    static ``S#{session_id}`` form:

      - Legacy rows (un-migrated): base table, ``SK begins_with 'S#ACTIVE#'`` (the SK
        encodes ``lastMessageAt``, so it sorts by recency natively).
      - Migrated rows: ``SessionRecencyIndex`` GSI (``GSI4_PK=USER#{id}``,
        ``GSI4_SK={lastMessageAt}#{session_id}``), sparse + active-only.

    A session is in exactly one source at a time (a migrated row's base SK no longer
    matches ``S#ACTIVE#`` and it has GSI4 keys; an un-migrated row has neither), so
    the two result sets are disjoint — dedupe by ``session_id`` is belt-and-suspenders
    for the brief mid-migration instant.

    Pagination uses a **value cursor** (``{lastMessageAt}#{session_id}``), not a
    per-source ``LastEvaluatedKey``, so a page is derived independently from the last
    returned position with no cross-page buffering. Fetching ``limit + 1`` valid rows
    from each source is provably sufficient to know whether another page exists.

    If ``SessionRecencyIndex`` does not exist yet (code deployed before the CDK GSI),
    the GSI query is skipped and the read degrades to legacy-only.

    Kept until the migration completes; Phase 3 collapses this to GSI-only.
    """
    try:
        import boto3
        from boto3.dynamodb.conditions import Key
        from botocore.exceptions import ClientError

        table = get_dynamodb_table(table_name)

        cursor = _decode_list_cursor(next_token)
        want = (limit + 1) if limit else None
        pk = f'USER#{user_id}'

        # GSI-only once the migration is complete (marker set); otherwise dual-read
        # the union so un-migrated legacy rows stay visible — for downstream/forked
        # deployments that haven't run the Phase 2 backfill yet.
        gsi_only = _is_session_migration_complete(table)

        # Migrated source: SessionRecencyIndex GSI. GSI4_SK < '{la}#{sid}' is a clean
        # strict-less resume.
        if cursor:
            la, sid = cursor
            gsi_cond = Key('GSI4_PK').eq(pk) & Key('GSI4_SK').lt(f'{la}#{sid}')
        else:
            gsi_cond = Key('GSI4_PK').eq(pk)
        gsi_params: Dict[str, Any] = {
            'IndexName': 'SessionRecencyIndex',
            'KeyConditionExpression': gsi_cond,
            'ScanIndexForward': False,
        }
        if want:
            gsi_params['Limit'] = want
        gsi_failed = False
        try:
            gsi_sessions = _collect_valid_sessions(table, gsi_params, want)
        except ClientError as e:
            # An index that doesn't exist yet (code deployed ahead of the CDK GSI)
            # surfaces differently across engines: real DynamoDB raises
            # ValidationException ("The table does not have the specified index"),
            # while moto/table-absent raises ResourceNotFoundException. Catch both
            # (scoped by message for the ValidationException so genuinely malformed
            # queries still surface) and degrade to legacy-only.
            err = e.response.get('Error', {})
            code = err.get('Code')
            missing_index = code == 'ResourceNotFoundException' or (
                code == 'ValidationException' and 'specified index' in err.get('Message', '')
            )
            if missing_index:
                logger.warning(
                    "SessionRecencyIndex unavailable (%s); falling back to legacy-only "
                    "session listing", code
                )
                gsi_sessions = []
                gsi_failed = True
            else:
                raise

        # Legacy source: base table, S#ACTIVE# prefix. Skipped once migration is
        # complete (GSI-only), UNLESS the GSI query failed — then fall back to legacy
        # regardless so a transient index error never blanks the list. Resuming after
        # a cursor uses between('S#ACTIVE#', 'S#ACTIVE#{la}#{sid}') — a single range
        # condition that keeps the prefix filter while bounding the upper end
        # (inclusive; the exact cursor row is dropped by the strict-less filter below).
        if gsi_only and not gsi_failed:
            legacy_sessions: list[SessionMetadata] = []
        else:
            if cursor:
                la, sid = cursor
                legacy_cond = Key('PK').eq(pk) & Key('SK').between('S#ACTIVE#', f'S#ACTIVE#{la}#{sid}')
            else:
                legacy_cond = Key('PK').eq(pk) & Key('SK').begins_with('S#ACTIVE#')
            legacy_params: Dict[str, Any] = {
                'KeyConditionExpression': legacy_cond,
                'ScanIndexForward': False,
            }
            if want:
                legacy_params['Limit'] = want
            legacy_sessions = _collect_valid_sessions(table, legacy_params, want)

        # Merge: sort by (lastMessageAt, sessionId) descending, drop anything not
        # strictly older than the cursor (removes the inclusive legacy cursor row),
        # dedupe by session_id.
        combined = legacy_sessions + gsi_sessions
        if cursor:
            combined = [s for s in combined if (s.last_message_at, s.session_id) < cursor]
        combined.sort(key=lambda s: (s.last_message_at, s.session_id), reverse=True)

        seen: set = set()
        deduped: list[SessionMetadata] = []
        for s in combined:
            if s.session_id in seen:
                continue
            seen.add(s.session_id)
            deduped.append(s)

        has_more = bool(limit) and len(deduped) > limit
        sessions = deduped[:limit] if limit else deduped
        next_page_token = _encode_list_cursor(sessions[-1]) if (has_more and sessions) else None

        logger.info(f"Listed {len(sessions)} sessions for user {user_id} from DynamoDB")

        return sessions, next_page_token

    except Exception as e:
        logger.error(f"Failed to list user sessions from DynamoDB: {e}", exc_info=True)
        # Propagate error - session listing failures should be visible to the user
        from fastapi import HTTPException
        from apis.shared.errors import ErrorCode, create_error_response
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Failed to list user sessions from database",
                detail=str(e)
            )
        )


async def list_project_sessions(
    user_id: str,
    project_id: str,
    limit: int = 50,
    next_token: Optional[str] = None,
) -> Tuple[list[SessionMetadata], Optional[str]]:
    """One member's active sessions in one project, newest first (ProjectSessionIndex).

    Only the caller's own sessions: the index partition is per member, so a
    project's tasks are never listed across people. Uses the same value cursor as
    ``list_user_sessions``. While the index is still building, or absent, the list
    is empty rather than an error (``dynamo_errors``).
    """
    from boto3.dynamodb.conditions import Key
    from botocore.exceptions import ClientError

    from apis.shared.dynamo_errors import is_missing_index_error, log_missing_index

    table_name = os.environ.get('DYNAMODB_SESSIONS_METADATA_TABLE_NAME')
    if not table_name:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")
    table = get_dynamodb_table(table_name)

    condition = Key('GSI5_PK').eq(_project_gsi_pk(project_id, user_id))
    cursor = _decode_list_cursor(next_token)
    if cursor:
        la, sid = cursor
        condition = condition & Key('GSI5_SK').lt(f'{la}#{sid}')
    want = limit + 1
    params: Dict[str, Any] = {
        'IndexName': PROJECT_SESSION_INDEX,
        'KeyConditionExpression': condition,
        'ScanIndexForward': False,
        'Limit': want,
    }
    try:
        sessions = _collect_valid_sessions(table, params, want)
    except ClientError as e:
        if is_missing_index_error(e):
            log_missing_index(PROJECT_SESSION_INDEX, "a project's tasks")
            return [], None
        raise

    has_more = len(sessions) > limit
    page = sessions[:limit]
    return page, (_encode_list_cursor(page[-1]) if has_more and page else None)


def _deep_merge(base: dict, updates: dict) -> dict:
    """
    Deep merge two dictionaries

    Args:
        base: Base dictionary (existing data)
        updates: Updates to apply (new data)

    Returns:
        Merged dictionary

    Note:
        Updates take precedence. Nested dictionaries are merged recursively.
    """
    result = base.copy()

    for key, value in updates.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            # Recursively merge nested dictionaries
            result[key] = _deep_merge(result[key], value)
        else:
            # Overwrite with new value
            result[key] = value

    return result


# ============================================================================
# Pending OAuth interrupts
# ============================================================================
#
# Pending interrupts persist the breadcrumb the SSE stream emits when the
# agent pauses on `oauth_required`, so the frontend can rediscover them on
# reload. We do read-modify-write through the SessionLookupIndex GSI:
# OAuth flows are rare and one-at-a-time per user, so the simplicity wins
# over an UpdateExpression with list_append/REMOVE-by-index gymnastics.


def _interrupts_to_dynamo(interrupts: Iterable[PendingInterrupt]) -> List[Dict[str, Any]]:
    """Serialize PendingInterrupt list for DynamoDB storage (camelCase keys)."""
    return [item.model_dump(by_alias=True, exclude_none=True) for item in interrupts]


def _dedupe_interrupt_dicts(raw: Any) -> List[Dict[str, Any]]:
    """Last-write-wins dedupe of raw interrupt dicts by ``interruptId``.

    ``add_pending_interrupt`` uses ``list_append`` to be race-free against
    concurrent writers, which means re-emits of the same interrupt across
    stream replays accumulate as duplicate list entries. Storage-layer
    callers run this on the raw list before handing it to the model so
    Pydantic validation sees a clean list. Insertion order of the first
    occurrence is preserved.
    """
    if not raw or not isinstance(raw, list):
        return []
    by_id: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        iid = entry.get("interruptId") or entry.get("interrupt_id")
        if not iid:
            continue
        if iid not in by_id:
            order.append(iid)
        by_id[iid] = entry
    return [by_id[iid] for iid in order]


def _interrupts_from_dynamo(raw: Any) -> List[PendingInterrupt]:
    """Parse stored interrupt entries with dedupe and corrupted-entry tolerance."""
    parsed: List[PendingInterrupt] = []
    for entry in _dedupe_interrupt_dicts(raw):
        try:
            parsed.append(PendingInterrupt.model_validate(entry))
        except Exception as exc:  # pragma: no cover — corrupted entry shouldn't break load
            logger.warning("Skipping unparseable pending_interrupts entry: %s", exc)
    return parsed


async def add_pending_interrupt(
    session_id: str,
    user_id: str,
    interrupt: PendingInterrupt,
) -> None:
    """Append a pending OAuth interrupt to the session record.

    Uses ``list_append`` with ``if_not_exists`` so concurrent writers can't
    lose each other's entries — no read-modify-write window. Re-emits of
    the same ``interrupt_id`` across stream replays accumulate as duplicate
    list entries and are collapsed last-write-wins by
    ``_interrupts_from_dynamo`` on read.

    No-op when the session metadata record is missing (preview sessions,
    sessions deleted mid-turn). The frontend will fall back to its in-memory
    consent state in that case.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping pending_interrupts persistence")
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info("Skipping pending_interrupts add — session %s not found", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning("Session %s has no SK; cannot update pending_interrupts", session_id)
            return

        new_entry = interrupt.model_dump(by_alias=True, exclude_none=True)

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #pi = list_append(if_not_exists(#pi, :empty), :new)",
            ExpressionAttributeNames={"#pi": "pendingInterrupts"},
            ExpressionAttributeValues={":empty": [], ":new": [new_entry]},
        )
        logger.info(
            "Persisted pending_interrupt %s (provider=%s) for session %s",
            interrupt.interrupt_id, interrupt.provider_id, session_id,
        )
    except Exception as e:
        # Persistence failure must not break the live SSE flow — the in-memory
        # consent on the live tab still works; refresh-resume just won't.
        logger.error("Failed to persist pending_interrupt: %s", e, exc_info=True)


async def add_export_receipt(
    session_id: str,
    user_id: str,
    receipt: ExportReceipt,
) -> None:
    """Append an export receipt to the session record.

    Called after a conversation is successfully saved out to a connected app
    (e.g. Google Drive) so the SPA can restore a "Saved · Open" affordance
    after a reload. Uses ``list_append`` with ``if_not_exists`` so it can run
    concurrently with the full-row ``store_session_metadata`` merge and other
    targeted writers without a read-modify-write window — the same idiom as
    ``add_pending_interrupt``.

    Best-effort: a persistence failure is logged and swallowed. The export
    itself already succeeded and the endpoint returns the receipt in its
    response, so the live tab still shows the link — only reload-survival is
    lost. No-op when the session metadata row is missing.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping export receipt persistence")
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info("Skipping export receipt add — session %s not found", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning("Session %s has no SK; cannot persist export receipt", session_id)
            return

        new_entry = receipt.model_dump(by_alias=True, exclude_none=True)

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #er = list_append(if_not_exists(#er, :empty), :new)",
            ExpressionAttributeNames={"#er": "exportReceipts"},
            ExpressionAttributeValues={":empty": [], ":new": [new_entry]},
        )
        logger.info(
            "Persisted export receipt (connector=%s, file=%s) for session %s",
            receipt.connector_id, receipt.file_id, session_id,
        )
    except Exception as e:
        logger.error("Failed to persist export receipt: %s", e, exc_info=True)


async def remove_pending_interrupts(
    session_id: str,
    user_id: str,
    interrupt_ids: Iterable[str],
) -> None:
    """Drop the given ``interrupt_ids`` from the session's pending list.

    No-op for unknown ids and missing sessions. Used by the resume path
    (after the agent successfully completes the resumed turn) and by the
    explicit dismiss endpoint.
    """
    drop_set = {iid for iid in interrupt_ids if iid}
    if not drop_set:
        return

    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            return

        sk = existing.get("SK")
        if not sk:
            return

        current = _interrupts_from_dynamo(existing.get("pendingInterrupts") or [])
        kept = [p for p in current if p.interrupt_id not in drop_set]

        if len(kept) == len(current):
            return  # Nothing matched

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #pi = :pi",
            ExpressionAttributeNames={"#pi": "pendingInterrupts"},
            ExpressionAttributeValues={":pi": _interrupts_to_dynamo(kept)},
        )
        logger.info(
            "Cleared %d pending_interrupt(s) from session %s",
            len(current) - len(kept), session_id,
        )
    except Exception as e:
        logger.error("Failed to remove pending_interrupts: %s", e, exc_info=True)


async def clear_pending_interrupts(
    session_id: str, user_id: str, snapshot: Optional["SessionMetaSnapshot"] = None
) -> None:
    """Drop every pending-interrupt breadcrumb for a session.

    Distinct from :func:`remove_pending_interrupts`, which drops specific ids
    as they are resolved. This is the "supersede" form, for when a fresh turn
    abandons a paused one: the breadcrumbs are one of only two records of that
    turn, and once its ``pausedTurn`` snapshot is gone the turn can no longer
    be resumed at all.

    A breadcrumb that outlives its snapshot re-renders a prompt whose only
    working action is dismissal — the resume route 400s on an interrupt id the
    rebuilt agent has never heard of, so the user gets an error for answering
    the question the app just asked them. Nothing used to clear them on
    abandonment: the two ``remove_pending_interrupts`` call sites are resume
    cleanup and the explicit dismiss endpoint, neither of which a user reaches
    by simply typing something else.

    Deliberately NOT folded into ``clear_paused_turn``. That function clears
    only the snapshot, which ``test_paused_turn_independent_of_pending_interrupts``
    pins on purpose, and it is also called on the resume-success and
    expired-snapshot paths where the narrower cleanup is already correct. The
    supersede policy belongs at the call site that owns it, next to
    ``clear_interrupted_turn`` and ``clear_truncated_turn``.

    Best-effort: a write failure logs but never breaks the turn.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        # The preamble reads this row once and shares it (PR-2); `None` keeps
        # the original per-call read for every other caller.
        existing = (
            snapshot.row
            if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if not existing:
            return

        sk = existing.get("SK")
        if not sk:
            return

        current = existing.get("pendingInterrupts") or []
        if not current:
            return  # Already clear

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #pi",
            ExpressionAttributeNames={"#pi": "pendingInterrupts"},
        )
        logger.info(
            "Cleared %d superseded pending_interrupt(s) for session %s",
            len(current), session_id,
        )
    except Exception as e:
        logger.error("Failed to clear pending_interrupts: %s", e, exc_info=True)


async def get_pending_interrupts(session_id: str, user_id: str) -> List[PendingInterrupt]:
    """Return the current pending OAuth interrupts for a session.

    Returns an empty list when the session doesn't exist or has none.
    """
    metadata = await get_session_metadata(session_id, user_id)
    if not metadata:
        return []
    return list(metadata.pending_interrupts or [])


async def set_paused_turn(
    session_id: str,
    user_id: str,
    snapshot: PausedTurnSnapshot,
) -> None:
    """Persist (or replace) the agent-construction snapshot for a paused turn.

    Idempotent overwrite: re-emits within the same turn replace the prior
    snapshot rather than accumulating, since the snapshot is turn-scoped
    rather than interrupt-scoped — multiple OAuth interrupts in a single
    turn share the same construction context.

    No-op when the session metadata record is missing or when the table
    name env var is unset (preview/anonymous flows).
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping paused_turn persistence")
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info("Skipping paused_turn write — session %s not found", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning("Session %s has no SK; cannot update paused_turn", session_id)
            return

        snapshot_dict = _convert_floats_to_decimal(
            snapshot.model_dump(by_alias=True, exclude_none=True)
        )

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #pt = :pt",
            ExpressionAttributeNames={"#pt": "pausedTurn"},
            ExpressionAttributeValues={":pt": snapshot_dict},
        )
        logger.info("Persisted paused_turn snapshot for session %s", session_id)
    except Exception as e:
        # Best-effort: a write failure shouldn't break the live SSE flow.
        # The same-process resume still works via the in-memory agent cache.
        logger.error("Failed to persist paused_turn: %s", e, exc_info=True)


async def get_paused_turn(session_id: str, user_id: str) -> Optional[PausedTurnSnapshot]:
    """Return the persisted paused-turn snapshot for a session, if any."""
    metadata = await get_session_metadata(session_id, user_id)
    if not metadata:
        return None
    return metadata.paused_turn


#: How long a resume's claim on its pause holds before another answer may take it. A resume's
#: stream ends within 600 s, and the scheduled-runs worker that drives an inbox resume times out
#: at 15 minutes, so a claim this old belongs to a resume that died without releasing it.
PAUSED_TURN_CLAIM_STALE_SECONDS = 15 * 60

#: The claim's field inside ``pausedTurn``. Nested so that writing the next pause
#: (``set_paused_turn`` replaces the whole map) or ending this one (``clear_paused_turn``)
#: drops it with no write of its own. ``PausedTurnSnapshot`` ignores the extra key.
_RESUME_CLAIM_FIELD = "resumeClaim"


@dataclass(frozen=True)
class PausedTurnClaim:
    """What a resume found when it claimed its pause (``claim_paused_turn``).

    ``claimed``: this resume holds the pause and may run it, from ``snapshot``.
    ``taken``: another resume of the same pause holds it, so this one must not run.
    ``missing``: no pause is left (answered and finished, superseded, or never written).
    ``unguarded``: no row to claim on (no table, or the preamble read none), so the
    snapshot was read as before and nothing is held.
    """

    outcome: Literal["claimed", "taken", "missing", "unguarded"]
    snapshot: Optional[PausedTurnSnapshot] = None
    owner: Optional[str] = None
    session_id: Optional[str] = None
    user_id: Optional[str] = None


async def claim_paused_turn(
    session_id: str, user_id: str, meta: "SessionMetaSnapshot"
) -> PausedTurnClaim:
    """Claim a session's pause for one resume, and return its snapshot.

    Two answers to one pause (the bell and the conversation, two tabs, a phone) each send a
    resume, and a resume takes the session lease with ``force`` so that nothing blocks it.
    Without a claim both would run the paused turn, each writing its own result for the one
    paused tool call (#2486). The claim is one conditional ``UpdateItem`` on the ``META`` row
    the preamble already read: it stamps an owner on ``pausedTurn`` unless a live claim is
    there, and returns the row, so it **replaces** the snapshot read a resume made before and
    adds no round trip. Whichever answer arrives first wins, by whichever path.

    The claim lasts until the pause ends (the resume finishes and clears ``pausedTurn``, or
    pauses again and replaces it), or until the resume releases it
    (``release_paused_turn_claim``), or until it is ``PAUSED_TURN_CLAIM_STALE_SECONDS`` old.

    Fails open, like the session lease: any error other than a lost condition reads the
    snapshot without a claim (``unguarded``), so a DynamoDB fault never blocks a resume.
    """
    import time
    import uuid

    from botocore.exceptions import ClientError

    table_name = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    row = meta.row if meta is not None else None
    sk = row.get("SK") if row else None
    if not table_name or not sk:
        return PausedTurnClaim("unguarded", snapshot=await get_paused_turn(session_id, user_id))

    table = get_dynamodb_table(table_name)
    owner = uuid.uuid4().hex
    now = int(time.time())
    # One retry, for a row whose SK moved (it carries `last_message_at`) after the preamble read.
    for _ in range(2):
        try:
            response = await asyncio.to_thread(
                table.update_item,
                Key={"PK": f"USER#{user_id}", "SK": sk},
                UpdateExpression="SET #pt.#rc = :claim",
                ConditionExpression=(
                    "attribute_exists(#pt) AND "
                    "(attribute_not_exists(#pt.#rc) OR #pt.#rc.#at < :stale)"
                ),
                ExpressionAttributeNames={"#pt": "pausedTurn", "#rc": _RESUME_CLAIM_FIELD, "#at": "at"},
                ExpressionAttributeValues={
                    ":claim": {"owner": owner, "at": now},
                    ":stale": now - PAUSED_TURN_CLAIM_STALE_SECONDS,
                },
                ReturnValues="ALL_NEW",
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                logger.warning("Could not claim the paused turn of %s; resuming unguarded", session_id, exc_info=True)
                return PausedTurnClaim("unguarded", snapshot=await get_paused_turn(session_id, user_id))
            old = e.response.get("Item")
            if old is not None:
                return PausedTurnClaim("taken" if "pausedTurn" in old else "missing")
            fresh = await _get_session_by_gsi(session_id, user_id, table)
            fresh_sk = fresh.get("SK") if fresh else None
            if not fresh_sk or fresh_sk == sk:
                return PausedTurnClaim("missing")
            sk = fresh_sk
            continue
        except Exception:
            logger.warning("Could not claim the paused turn of %s; resuming unguarded", session_id, exc_info=True)
            return PausedTurnClaim("unguarded", snapshot=await get_paused_turn(session_id, user_id))
        item = _convert_decimal_to_float(response.get("Attributes") or {})
        try:
            snapshot = PausedTurnSnapshot.model_validate(item.get("pausedTurn") or {})
        except Exception:
            logger.error("Claimed an unreadable paused turn for %s", session_id, exc_info=True)
            snapshot = None
        logger.info("Claimed the paused turn of %s (owner=%s)", session_id, owner)
        return PausedTurnClaim("claimed", snapshot=snapshot, owner=owner, session_id=session_id, user_id=user_id)
    return PausedTurnClaim("missing")


async def release_paused_turn_claim(session_id: str, user_id: str, owner: str) -> None:
    """Give a pause back after a resume that didn't end it, so the next answer can run it.

    Called when a claimed resume ends without finishing or re-pausing the turn: a refusal (an
    unknown interrupt id), an error before the stream, or a stream that stopped early. Removes
    only this owner's claim. Reads the row first and writes nothing when the claim is already
    gone, which is the usual case: a finished resume cleared ``pausedTurn``, and a re-paused one
    replaced it. Runs after the stream, never before the first token. Best-effort.
    """
    table_name = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not table_name or not owner:
        return
    try:
        table = get_dynamodb_table(table_name)
        existing = await _get_session_by_gsi(session_id, user_id, table)
        sk = existing.get("SK") if existing else None
        claim = ((existing or {}).get("pausedTurn") or {}).get(_RESUME_CLAIM_FIELD) or {}
        if not sk or claim.get("owner") != owner:
            return
        await asyncio.to_thread(
            table.update_item,
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #pt.#rc",
            ConditionExpression="#pt.#rc.#o = :owner",
            ExpressionAttributeNames={"#pt": "pausedTurn", "#rc": _RESUME_CLAIM_FIELD, "#o": "owner"},
            ExpressionAttributeValues={":owner": owner},
        )
        logger.info("Released the paused-turn claim of %s (owner=%s)", session_id, owner)
    except Exception as e:
        code = getattr(e, "response", {}).get("Error", {}).get("Code")
        if code != "ConditionalCheckFailedException":
            logger.warning("Could not release the paused-turn claim of %s", session_id, exc_info=True)


async def clear_paused_turn(
    session_id: str,
    user_id: str,
    snapshot: Optional["SessionMetaSnapshot"] = None,
    *,
    watch_resume_report: Optional[Dict[str, Any]] = None,
) -> None:
    """Drop the paused-turn snapshot for a session.

    Called on successful resume completion, on explicit dismiss, and at the
    start of a non-resume invocation so a stale snapshot from an abandoned
    turn doesn't poison a fresh one.

    ``watch_resume_report`` is a finished watch-run resume's ``report``
    (``scheduled_prompts.conversation_resume``), written in the **same** update
    that removes the pause: the scheduled-runs worker treats "pause gone" as
    "the resume is over", so a record written after the clear could be missed.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        # The preamble reads this row once and shares it (PR-2); `None` keeps
        # the original per-call read for every other caller.
        existing = (
            snapshot.row
            if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if not existing:
            return

        sk = existing.get("SK")
        if not sk:
            return

        if "pausedTurn" not in existing:
            return  # Already clear

        if watch_resume_report is not None:
            from apis.shared.scheduled_prompts.conversation_resume import WATCH_RESUME_REPORT_ATTR

            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": sk},
                UpdateExpression="REMOVE #pt SET #wr = :wr",
                ExpressionAttributeNames={"#pt": "pausedTurn", "#wr": WATCH_RESUME_REPORT_ATTR},
                ExpressionAttributeValues={":wr": _convert_floats_to_decimal(watch_resume_report)},
            )
        else:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": sk},
                UpdateExpression="REMOVE #pt",
                ExpressionAttributeNames={"#pt": "pausedTurn"},
            )
        logger.info("Cleared paused_turn for session %s", session_id)
    except Exception as e:
        logger.error("Failed to clear paused_turn: %s", e, exc_info=True)


async def set_browser_session(
    session_id: str,
    user_id: str,
    ref: Dict[str, Any],
) -> None:
    """Project the conversation's browser session onto its metadata row.

    Spec D4. The agent-side source of truth is ``agent.state``, which the
    Strands session manager restores from AgentCore Memory — a store app-api
    cannot read. app-api is where the live-view route has to live (the
    AgentCore Runtime data plane proxies only ``/invocations`` and ``/ping``,
    so a route on inference-api would 404 in cloud), and it needs the browser
    session's identity to mint a URL. Hence this projection.

    Idempotent overwrite. Per the "one session can be served by more than one
    agent" rule, readers must re-read this row rather than caching it on an
    agent instance.

    **Identifiers only.** Anything URL-shaped is rejected before the write: a
    live-view URL is SigV4 query-signed with a 300-second cap, so a persisted
    one is stale by the time anything reads it back, and persisting one at all
    is the mistake PR #1101 already paid for once.

    No-op when the session metadata record is missing or the table env var is
    unset (preview/anonymous flows).
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning(
            "DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping browser_session persistence"
        )
        return

    try:
        from apis.shared.browser_takeover import assert_no_url

        assert_no_url(ref)
    except ValueError as e:
        logger.error("Refusing to persist browser_session: %s", e)
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info(
                "Skipping browser_session write — session %s not found", session_id
            )
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning(
                "Session %s has no SK; cannot update browser_session", session_id
            )
            return

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #bs = :bs",
            ExpressionAttributeNames={"#bs": "browserSession"},
            ExpressionAttributeValues={":bs": _convert_floats_to_decimal(ref)},
        )
        logger.info("Persisted browser_session for session %s", session_id)
    except Exception as e:
        # Best-effort: a write failure must not break the live SSE flow. The
        # cost is that app-api cannot mint a live view for this takeover, so
        # the user sees the prompt without a working viewer — degraded, not
        # broken, and the turn still resumes on skip.
        logger.error("Failed to persist browser_session: %s", e, exc_info=True)


async def clear_browser_session(session_id: str, user_id: str) -> None:
    """Drop the browser-session projection for a conversation.

    Called when the browser session ends. Leaving a stale row behind would have
    app-api mint live-view URLs for a session that no longer exists.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing or not existing.get("SK"):
            return
        if "browserSession" not in existing:
            return  # Already clear

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": existing["SK"]},
            UpdateExpression="REMOVE #bs",
            ExpressionAttributeNames={"#bs": "browserSession"},
        )
        logger.info("Cleared browser_session for session %s", session_id)
    except Exception as e:
        logger.error("Failed to clear browser_session: %s", e, exc_info=True)


async def get_browser_session(
    session_id: str, user_id: str
) -> Optional[Dict[str, Any]]:
    """Return the persisted browser-session projection, if any."""
    metadata = await get_session_metadata(session_id, user_id)
    if not metadata:
        return None
    return metadata.browser_session


async def set_truncated_turn(session_id: str, user_id: str) -> None:
    """Mark that the last turn ended in a recoverable max_tokens truncation.

    Lets the client re-show the "Continue" affordance after a page refresh
    (the truncated partial assistant message is already in AgentCore Memory;
    this flag is the only missing piece). Idempotent overwrite. Best-effort:
    a write failure logs but never breaks the live SSE flow. No-op when the
    session record is missing or the table env var is unset.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping truncated_turn persistence")
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info("Skipping truncated_turn write — session %s not found", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning("Session %s has no SK; cannot update truncated_turn", session_id)
            return

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #ltc = :ltc",
            ExpressionAttributeNames={"#ltc": "lastTurnContinuable"},
            ExpressionAttributeValues={":ltc": True},
        )
        logger.info("Persisted truncated_turn marker for session %s", session_id)
    except Exception as e:
        logger.error("Failed to persist truncated_turn: %s", e, exc_info=True)


async def clear_truncated_turn(
    session_id: str, user_id: str, snapshot: Optional["SessionMetaSnapshot"] = None
) -> None:
    """Drop the truncated-turn marker.

    Called at the start of any new turn that isn't an interrupt-resume
    (fresh turn or a max_tokens continuation), so a stale marker can't
    resurrect "Continue" against a turn the user moved past. If a
    continuation itself re-truncates, the intercept re-sets the marker.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        # The preamble reads this row once and shares it (PR-2); `None` keeps
        # the original per-call read for every other caller.
        existing = (
            snapshot.row
            if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if not existing:
            return

        sk = existing.get("SK")
        if not sk:
            return

        if "lastTurnContinuable" not in existing:
            return  # Already clear

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #ltc",
            ExpressionAttributeNames={"#ltc": "lastTurnContinuable"},
        )
        logger.info("Cleared truncated_turn for session %s", session_id)
    except Exception as e:
        logger.error("Failed to clear truncated_turn: %s", e, exc_info=True)


# Interrupt-reason precedence, strongest first. Rank = how much the reason
# actually tells us, which is why the client-attested ones outrank the
# server's fallback: `connection_lost` is stamped whenever a stream is torn
# down and nothing said why, so a refresh, a dead socket and a platform-side
# idle timeout are indistinguishable under it. A reason may only overwrite a
# same-or-weaker one (see `set_interrupted_turn`).
_REASON_RANK = {
    "unknown": 0,
    "connection_lost": 1,
    "navigated_away": 2,
    "user_stopped": 3,
}


async def set_interrupted_turn(
    session_id: str,
    user_id: str,
    reason: str = "unknown",
    source: str = "cancellation",
) -> None:
    """Mark that the last turn was interrupted before completion.

    Interruptions come from two racing sources that write the same session
    record: the client signal (app-api ``POST /sessions/{id}/interrupt`` —
    ``user_stopped`` from the Stop button, ``navigated_away`` from the
    page-lifecycle handler) and the stream cancellation backstop
    (inference-api, ``connection_lost`` fallback).

    Precedence is by ``_REASON_RANK``: a write only lands if no *stronger*
    reason is already recorded, enforced as a DynamoDB condition against the
    pre-update item, so the outcome is correct regardless of which source
    wins the race. The ranking is by how much the reason actually tells us —
    a client-attested reason outranks the server's fallback, which is
    literally "the stream died and nothing told us why".

    Note this used to protect only ``user_stopped``, which meant the
    ``connection_lost`` backstop could overwrite any other reason it raced.
    That was harmless while ``user_stopped`` was the only client reason;
    with ``navigated_away`` it would silently erase the attribution this
    exists to capture.

    Idempotent. Best-effort: a write failure logs but never breaks the live
    flow. No-op when the session record is missing or the table env var is
    unset.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        logger.warning("DYNAMODB_SESSIONS_METADATA_TABLE_NAME not set; skipping interrupted_turn persistence")
        return

    if reason not in _REASON_RANK:
        reason = "unknown"

    try:
        from datetime import datetime, timezone
        from botocore.exceptions import ClientError

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info("Skipping interrupted_turn write — session %s not found", session_id)
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning("Session %s has no SK; cannot update interrupted_turn", session_id)
            return

        now_iso = datetime.now(timezone.utc).isoformat()
        update_kwargs: dict = {
            "Key": {"PK": f"USER#{user_id}", "SK": sk},
            "UpdateExpression": "SET #lti = :lti, #ltr = :ltr, #ltia = :ltia",
            "ExpressionAttributeNames": {
                "#lti": "lastTurnInterrupted",
                "#ltr": "lastTurnInterruptReason",
                "#ltia": "lastTurnInterruptedAt",
            },
            "ExpressionAttributeValues": {
                ":lti": True,
                ":ltr": reason,
                ":ltia": now_iso,
            },
        }

        # A write must not clobber a reason that says more than this one
        # does. Guard against every strictly-stronger reason; evaluated
        # against the pre-update item, so it is race-safe regardless of
        # which source writes first. The strongest reason has no stronger
        # peers, so it writes unconditionally.
        stronger = [r for r, rank in _REASON_RANK.items() if rank > _REASON_RANK[reason]]
        if stronger:
            clauses = []
            for i, r in enumerate(stronger):
                placeholder = f":stronger{i}"
                clauses.append(f"#ltr <> {placeholder}")
                update_kwargs["ExpressionAttributeValues"][placeholder] = r
            update_kwargs["ConditionExpression"] = (
                "attribute_not_exists(#ltr) OR (" + " AND ".join(clauses) + ")"
            )

        try:
            table.update_item(**update_kwargs)
            logger.info(
                "Persisted interrupted_turn marker for session %s (reason=%s, source=%s)",
                session_id, reason, source,
            )
        except ClientError as ce:
            if ce.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                logger.info(
                    "Skipping interrupted_turn downgrade for session %s — user_stopped already recorded",
                    session_id,
                )
            else:
                raise
    except Exception as e:
        logger.error("Failed to persist interrupted_turn: %s", e, exc_info=True)


async def clear_interrupted_turn(
    session_id: str, user_id: str, snapshot: Optional["SessionMetaSnapshot"] = None
) -> Optional[str]:
    """Pop the interrupted-turn marker, returning the reason it recorded.

    Called at the start of any new turn that isn't an interrupt-resume, so a
    stale marker can't resurrect the "response interrupted" state against a
    turn the user has already moved past. The return value lets the same
    single read+write also drive the next-turn model note (see the
    interruption-note prepend in inference-api's invocations route) —
    ``None`` when no marker was set.

    The REMOVE uses ``ReturnValues=UPDATED_OLD`` so the pop is atomic at the
    write: a marker updated between the GSI lookup and the update is still
    captured and cleared. Best-effort like its siblings — a failure logs and
    returns ``None``.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return None

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        # The preamble reads this row once and shares it (PR-2); `None` keeps
        # the original per-call read for every other caller.
        existing = (
            snapshot.row
            if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if not existing:
            return None

        sk = existing.get("SK")
        if not sk:
            return None

        if "lastTurnInterrupted" not in existing:
            return None  # Already clear

        response = table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #lti, #ltr, #ltia",
            ExpressionAttributeNames={
                "#lti": "lastTurnInterrupted",
                "#ltr": "lastTurnInterruptReason",
                "#ltia": "lastTurnInterruptedAt",
            },
            ReturnValues="UPDATED_OLD",
        )
        cleared_reason = (response.get("Attributes") or {}).get("lastTurnInterruptReason")
        logger.info(
            "Cleared interrupted_turn for session %s (reason=%s)",
            session_id, cleared_reason,
        )
        return cleared_reason if isinstance(cleared_reason, str) else None
    except Exception as e:
        logger.error("Failed to clear interrupted_turn: %s", e, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Unconsumed-attachment recovery
# ---------------------------------------------------------------------------
#
# WHY THIS EXISTS
# Inline document bytes are deliberately stripped from restored history
# (`TurnBasedSessionManager._strip_document_bytes`) — Bedrock rejects any
# request where two document blocks share a sanitized name, so an attachment
# is a one-shot: it reaches the model on the turn it was sent, and every later
# turn sees only a `[Document placeholder: ...]`.
#
# That is correct when the turn succeeds. When the turn DIES before the model
# ever read the documents — prod session `5f34d2b0`, 2026-08-31, where a
# ConverseStream carrying two PDFs failed with ServiceUnavailableException —
# the attachments are consumed by a turn that produced nothing, and the only
# recovery is for the user to notice and re-upload them by hand. In that
# incident the model had to ask for a re-upload, and the re-upload turn failed
# the same way.
#
# The marker is a write-ahead record of "these upload IDs were sent to the
# model this turn and have not been answered yet". It is written before the
# stream starts, cleared as soon as a turn produces an answer, and popped at
# the start of the next turn — so it can only ever influence the single turn
# that immediately follows a failure.
#
# The upload IDs are stable S3-backed references (see `get_file_resolver`), so
# storing them costs a handful of bytes and re-resolving them on the next turn
# reproduces exactly the bytes the user already uploaded. Nothing is copied
# into the session row.

# How long a pending-attachment marker stays eligible for recovery. Bounds the
# surprise case: a user who abandons a failed turn and returns to the same
# session days later, types something unrelated, and would otherwise silently
# pay to re-send documents they have forgotten about.
PENDING_ATTACHMENT_RECOVERY_TTL_SECONDS = 3600


async def set_pending_attachments(
    session_id: str, user_id: str, upload_ids: List[str]
) -> None:
    """Record the upload IDs this turn is sending inline, before the model call.

    Idempotent overwrite. Best-effort: a write failure logs and never breaks
    the turn — the only consequence is that a failed turn's attachments are
    not recoverable, i.e. the behavior before this existed.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table or not upload_ids:
        return

    try:
        from datetime import datetime, timezone

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            logger.info(
                "Skipping pending_attachments write — session %s not found", session_id
            )
            return

        sk = existing.get("SK")
        if not sk:
            logger.warning(
                "Session %s has no SK; cannot update pending_attachments", session_id
            )
            return

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="SET #pau = :pau, #paa = :paa",
            ExpressionAttributeNames={
                "#pau": "pendingAttachmentUploadIds",
                "#paa": "pendingAttachmentsAt",
            },
            ExpressionAttributeValues={
                ":pau": list(upload_ids),
                ":paa": datetime.now(timezone.utc).isoformat(),
            },
        )
        logger.info(
            "Recorded %d pending attachment(s) for session %s",
            len(upload_ids), session_id,
        )
    except Exception as e:
        logger.error("Failed to persist pending_attachments: %s", e, exc_info=True)


async def clear_pending_attachments(session_id: str, user_id: str) -> None:
    """Drop the pending-attachment marker — the model answered this turn.

    Called once a turn produces assistant content: whatever happens after
    that, Bedrock accepted and read the documents, so re-sending them on the
    next turn would only duplicate context the model already has.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return

    try:

        table = get_dynamodb_table(sessions_metadata_table)

        existing = await _get_session_by_gsi(session_id, user_id, table)
        if not existing:
            return

        sk = existing.get("SK")
        if not sk:
            return

        if "pendingAttachmentUploadIds" not in existing:
            return  # Already clear

        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #pau, #paa",
            ExpressionAttributeNames={
                "#pau": "pendingAttachmentUploadIds",
                "#paa": "pendingAttachmentsAt",
            },
        )
        logger.info("Cleared pending_attachments for session %s", session_id)
    except Exception as e:
        logger.error("Failed to clear pending_attachments: %s", e, exc_info=True)


async def pop_pending_attachments(
    session_id: str, user_id: str, snapshot: Optional["SessionMetaSnapshot"] = None
) -> List[str]:
    """Atomically take the pending-attachment upload IDs, clearing the marker.

    Returns the IDs only when the marker is younger than
    ``PENDING_ATTACHMENT_RECOVERY_TTL_SECONDS``; an older marker is still
    cleared but returns ``[]``, so a long-abandoned session never silently
    re-sends documents on an unrelated question.

    The REMOVE uses ``ReturnValues=UPDATED_OLD`` so the read and the clear are
    one write — a concurrent turn cannot recover the same attachments twice.
    Best-effort like its siblings: any failure returns ``[]``.
    """
    sessions_metadata_table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not sessions_metadata_table:
        return []

    try:
        from datetime import datetime, timezone

        table = get_dynamodb_table(sessions_metadata_table)

        # The preamble reads this row once and shares it (PR-2); `None` keeps
        # the original per-call read for every other caller.
        existing = (
            snapshot.row
            if snapshot is not None
            else await _get_session_by_gsi(session_id, user_id, table)
        )
        if not existing:
            return []

        sk = existing.get("SK")
        if not sk:
            return []

        if "pendingAttachmentUploadIds" not in existing:
            return []

        response = table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": sk},
            UpdateExpression="REMOVE #pau, #paa",
            ExpressionAttributeNames={
                "#pau": "pendingAttachmentUploadIds",
                "#paa": "pendingAttachmentsAt",
            },
            ReturnValues="UPDATED_OLD",
        )
        old = response.get("Attributes") or {}
        upload_ids = [u for u in (old.get("pendingAttachmentUploadIds") or []) if isinstance(u, str)]
        if not upload_ids:
            return []

        recorded_at = old.get("pendingAttachmentsAt")
        if isinstance(recorded_at, str):
            try:
                age = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(recorded_at)
                ).total_seconds()
            except ValueError:
                age = 0.0
            if age > PENDING_ATTACHMENT_RECOVERY_TTL_SECONDS:
                logger.info(
                    "Discarding %d pending attachment(s) for session %s — marker is %.0fs old",
                    len(upload_ids), session_id, age,
                )
                return []

        logger.info(
            "Recovered %d unconsumed attachment(s) for session %s",
            len(upload_ids), session_id,
        )
        return upload_ids
    except Exception as e:
        logger.error("Failed to pop pending_attachments: %s", e, exc_info=True)
        return []
