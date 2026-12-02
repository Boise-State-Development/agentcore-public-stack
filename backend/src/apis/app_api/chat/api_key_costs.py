"""Cost rows for API-key model calls, shared by every API-key route.

One call writes one ``C#`` row under the key's ``api-converse-<key>``
pseudo-session, whichever route served it, so quota, the release ledger and
the per-user cost summaries count it with no change. ``apiSurface`` says which
route that was ("api-converse" for scripts, "v1-messages",
"v1-chat-completions" and "v1-responses" for coding tools),
since the session id alone cannot tell them apart
(docs/specs/api-key-coding-tool-gateway.md §5.4 step 7).
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Optional

from apis.shared.costs.calculator import CostCalculator
from apis.shared.costs.pricing_config import create_pricing_snapshot
from apis.shared.models.models import ManagedModel
from apis.shared.sessions.metadata import store_message_metadata
from apis.shared.sessions.models import (
    Attribution,
    MessageMetadata,
    ModelInfo,
    PricingSnapshot,
    TokenUsage,
)

logger = logging.getLogger(__name__)

ApiSurface = Literal["api-converse", "v1-messages", "v1-chat-completions", "v1-responses"]


def api_key_session_id(key_id: str) -> str:
    """The pseudo-session every API-key call is costed and quota-checked under."""
    return f"api-converse-{key_id}"


def _pricing_snapshot_model(pricing: dict) -> Optional[PricingSnapshot]:
    """Validate the pricing dict for ``ModelInfo``, or None if it doesn't fit.

    ``wastedUsd`` reads the cache rates off this snapshot. A dict that does
    not validate costs the row its snapshot, never the row itself.
    """
    try:
        return PricingSnapshot.model_validate(pricing)
    except Exception:
        logger.warning("Pricing snapshot did not validate; recording cost without it")
        return None


def _long_context_threshold(record: Optional[ManagedModel], pricing: dict) -> Optional[int]:
    """The model's long-context line, from the catalog row or its pricing."""
    threshold = getattr(record, "long_context_threshold_tokens", None)
    if not isinstance(threshold, int):
        threshold = pricing.get("longContextThresholdTokens")
    return threshold if isinstance(threshold, int) and threshold > 0 else None


async def record_api_key_call_cost(
    user_id: str,
    key_id: str,
    model_id: str,
    usage: Dict[str, int],
    record: Optional[ManagedModel],
    fingerprints: Optional[Dict[str, Any]] = None,
    *,
    api_surface: ApiSurface,
    provider: str = "bedrock",
    long_ttl_write_tokens: Optional[int] = None,
    usage_estimated: Optional[Dict[str, str]] = None,
) -> None:
    """Price one API-key call and store its ``C#`` row.

    ``usage`` is in the Converse shape (``inputTokens`` exclusive of the cache
    buckets). ``long_ttl_write_tokens`` is the exact 1h-TTL share of the cache
    write when the provider reports it; it bills at 2x input (D4).
    ``usage_estimated`` is the field -> method map for figures that were
    estimated rather than reported (a stream the client left before its final
    usage); the row then carries ``usageEstimated`` and is not cache-classified.

    Fail-open: any error is logged and never re-raised, so the caller's
    response is not blocked.
    """
    session_id = api_key_session_id(key_id)
    try:
        pricing = await create_pricing_snapshot(model_id)
        if pricing is None:
            logger.warning("No pricing snapshot for model; skipping cost recording")
            return

        total_cost, breakdown = CostCalculator.calculate_message_cost(
            usage, pricing, long_ttl_write_tokens=long_ttl_write_tokens
        )

        token_usage = TokenUsage(
            inputTokens=usage.get("inputTokens", 0),
            outputTokens=usage.get("outputTokens", 0),
            totalTokens=usage.get("inputTokens", 0) + usage.get("outputTokens", 0),
            cacheReadInputTokens=usage.get("cacheReadInputTokens"),
            cacheWriteInputTokens=usage.get("cacheWriteInputTokens"),
        )

        model_info = ModelInfo(
            modelId=model_id,
            modelName=model_id,
            provider=provider,
            pricing_snapshot=_pricing_snapshot_model(pricing),
        )

        attribution = Attribution(
            userId=user_id,
            sessionId=session_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        # Extra fields (MessageMetadata has extra="allow"), named as the agent
        # path names them so the cost anatomy reads these rows like any other.
        extra: Dict[str, Any] = {"apiSurface": api_surface}
        if fingerprints:
            extra["prefixFingerprints"] = fingerprints
        threshold = _long_context_threshold(record, pricing)
        if threshold is not None:
            extra["longContextThreshold"] = threshold
        if breakdown.long_context:
            extra["longContext"] = True
        if usage_estimated:
            extra["usageEstimated"] = usage_estimated

        metadata = MessageMetadata(
            token_usage=token_usage,
            model_info=model_info,
            attribution=attribution,
            cost=total_cost,
            **extra,
        )

        await store_message_metadata(
            session_id=session_id,
            user_id=user_id,
            message_id=0,
            message_metadata=metadata,
        )
    except Exception:
        logger.error("Failed to record cost", exc_info=True)
