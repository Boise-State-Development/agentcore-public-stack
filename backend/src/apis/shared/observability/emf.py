"""CloudWatch Embedded Metric Format (EMF) emission for prompt-cache metrics.

EMF turns a structured log line into CloudWatch metrics with no SDK calls,
no batching agent, and no extra IAM: CloudWatch Logs extracts any log event
whose message is a JSON object carrying the ``_aws.CloudWatchMetrics``
directive. Both compute surfaces already ship stdout to CloudWatch Logs
(inference-api via its AgentCore Runtime log group, app-api via ECS awslogs),
so a raw JSON line on stdout is all that's needed.

The line must be *exactly* the JSON object — a ``[INFO] logger-name:`` prefix
from the app's standard formatter would break extraction — so this module
uses a dedicated non-propagating logger with a message-only formatter.
"""

import json
import logging
import os
import sys
import time
from typing import Optional

from apis.shared.build_info import build_stamp

_EMF_NAMESPACE = os.environ.get("EMF_NAMESPACE", "AgentCoreStack/PromptCache")

# Dedicated raw-JSON stdout logger. propagate=False keeps the app-level
# formatter (and its non-JSON prefixes) away from these lines.
#
# The leading newline starts every record on a fresh line. stdout is shared
# with anything in the process that writes to it, and an unterminated write
# (e.g. print(..., end="")) would otherwise become a prefix of the JSON, which
# CloudWatch then silently declines to extract. In the normal case this costs
# one blank line per record.
_emf_logger = logging.getLogger("apis.shared.observability.emf.raw")
if not _emf_logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("\n%(message)s"))
    _emf_logger.addHandler(_handler)
    _emf_logger.setLevel(logging.INFO)
    _emf_logger.propagate = False

logger = logging.getLogger(__name__)


def emit_prompt_cache_metrics(
    cache_read_tokens: int,
    cache_write_tokens: int,
    avoidable_miss: bool,
    wasted_usd: float = 0.0,
    model_id: Optional[str] = None,
    session_id: Optional[str] = None,
    cache_status: Optional[str] = None,
    agent_switched: bool = False,
    partial_miss: bool = False,
    model_switched: bool = False,
) -> None:
    """Emit one EMF record for a completed model call.

    Metrics (no dimensions — fleet-wide sums are the alerting target; the
    per-model/per-session detail rides along as queryable log properties):

    - ``CacheReadTokens`` / ``CacheWriteTokens``: fleet cache traffic; their
      ratio is the cache-efficiency dashboard line.
    - ``AvoidableMiss``: count of calls classified ``miss_avoidable`` — the
      alarm target (a prefix-stability regression shows up as a step change).
    - ``PartialMiss``: count of calls classified ``partial_miss`` — a leading
      segment hit while the rest of the prefix was re-written against a live
      entry. Its own metric rather than a roll-in to ``AvoidableMiss`` so the
      existing alarm keeps its meaning and the two failure shapes (cold prefix
      vs. sliver-hit prefix) stay separable.
    - ``PartialMissUsd``: the subset of ``WastedUsd`` that ``PartialMiss``
      calls contributed.
    - ``WastedUsd``: dollars attributed to re-writes of already-cached prefix
      bytes — ``miss_avoidable`` **and** ``partial_miss``, since the dollars
      are identical and the north-star waste metric wants them together.
    - ``AgentSwitchMiss``: the subset of ``AvoidableMiss`` explained by the turn
      running on a different Agent than the one before it — an ``@``-mention
      (Marketplace D11) genuinely re-writes the prefix. Emitted as its own metric
      rather than as a dimension on ``AvoidableMiss`` so the alarm target stays a
      single fleet-wide sum: subtract it to get unexplained waste, which is the
      number that should never step-change. `turnAgentId` rides along as a
      property, not a dimension, so per-Agent detail is queryable without
      multiplying metric streams.
    - ``ModelSwitchMiss``: the subset of ``AvoidableMiss`` explained by the call
      running on a different model than the one before it (a mid-conversation
      model switch, confirmed by the user against a cost estimate), and *not*
      already counted as ``AgentSwitchMiss``. Disjoint from it on purpose, so
      ``AvoidableMiss - AgentSwitchMiss - ModelSwitchMiss`` is unexplained waste
      without double-subtracting an ``@``-mention to an Agent that pins its own
      model.

    Best-effort: never raises.
    """
    try:
        record = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": _EMF_NAMESPACE,
                        "Dimensions": [[]],
                        "Metrics": [
                            {"Name": "CacheReadTokens", "Unit": "Count"},
                            {"Name": "CacheWriteTokens", "Unit": "Count"},
                            {"Name": "AvoidableMiss", "Unit": "Count"},
                            {"Name": "PartialMiss", "Unit": "Count"},
                            {"Name": "AgentSwitchMiss", "Unit": "Count"},
                            {"Name": "ModelSwitchMiss", "Unit": "Count"},
                            {"Name": "WastedUsd", "Unit": "None"},
                            {"Name": "PartialMissUsd", "Unit": "None"},
                        ],
                    }
                ],
            },
            "CacheReadTokens": int(cache_read_tokens or 0),
            "CacheWriteTokens": int(cache_write_tokens or 0),
            "AvoidableMiss": 1 if avoidable_miss else 0,
            "PartialMiss": 1 if partial_miss else 0,
            "AgentSwitchMiss": 1 if (avoidable_miss and agent_switched) else 0,
            "ModelSwitchMiss": 1 if (avoidable_miss and model_switched and not agent_switched) else 0,
            "WastedUsd": round(float(wasted_usd or 0.0), 6),
            "PartialMissUsd": round(float(wasted_usd or 0.0), 6) if partial_miss else 0.0,
        }
        if model_id:
            record["modelId"] = model_id
        if session_id:
            record["sessionId"] = session_id
        if cache_status:
            record["cacheStatus"] = cache_status
        # Properties, never dimensions: the release ledger slices by them in
        # Logs Insights (docs/specs/release-ledger.md D1).
        record.update(build_stamp())
        _emf_logger.info(json.dumps(record, separators=(",", ":")))
    except Exception as e:  # noqa: BLE001 - metrics must never break a request
        logger.debug("EMF emission skipped: %s", e)


def emit_emf_metrics(
    namespace: str,
    metrics: dict,
    properties: Optional[dict] = None,
    units: Optional[dict] = None,
    dimensions: Optional[dict] = None,
) -> None:
    """Emit one EMF record into ``namespace``. Never raises.

    The generic form of the two functions above, for callers whose namespace is not
    the prompt-cache one. It lives here rather than being re-implemented per feature
    because the parts that are easy to get wrong are not the JSON — they are the
    dedicated non-propagating logger and the message-only formatter above. A record
    written through the app's normal logger acquires an ``[INFO] name:`` prefix,
    CloudWatch Logs silently declines to extract it, and the metric simply never
    appears. Nothing errors; there is just no data, which is indistinguishable from
    "the thing being measured never happened".

    ``metrics`` maps metric name to numeric value; ``units`` optionally maps the
    same names to a CloudWatch unit, defaulting to ``None`` (a bare number).
    ``properties`` ride along as queryable log fields and are **not** dimensions —
    dimensions multiply metric streams, and most callers want fleet-wide
    aggregates with the detail available in Logs Insights. ``dimensions`` is for
    the exception: a small closed vocabulary, never an id.
    """
    try:
        units = units or {}
        record = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": namespace,
                        "Dimensions": [sorted(dimensions or {})],
                        "Metrics": [
                            {"Name": name, "Unit": units.get(name, "None")}
                            for name in metrics
                        ],
                    }
                ],
            },
        }
        record.update({name: value for name, value in metrics.items()})
        # Which build emitted the record, on every namespace, so a latency or
        # cost percentile can be read per version without a dimension. A
        # caller's own property of the same name wins.
        record.update(build_stamp())
        for key, value in (properties or {}).items():
            if value is not None:
                record[key] = value
        record.update({name: str(value) for name, value in (dimensions or {}).items()})
        _emf_logger.info(json.dumps(record, separators=(",", ":")))
    except Exception as e:  # noqa: BLE001 - metrics must never break a caller
        logger.debug("EMF emission skipped: %s", e)


def emit_unmetered_model_call(
    model_id: Optional[str],
    reason: str,
    surface: str,
    session_id: Optional[str] = None,
) -> None:
    """Emit one ``UnmeteredModelCall`` record for a model call that used tokens but priced to nothing.

    A call whose cost comes back ``None`` is written with no cost, so it never
    reaches the cost rollups or the user's quota: the usage is free and, until
    this metric, invisible — prod ran months of $0 Haiku and Nova Sonic rows
    before anyone read the rollup table (model-retirement spec §2). Any
    non-zero ``Sum`` is a catalog gap to fix, so the alarm threshold is zero.

    ``reason`` is ``no_pricing`` (no catalog row for the id) or
    ``calculation_failed`` (a row, but the calculator raised). ``surface`` names
    the caller (``chat``, ``voice``). Both, with the model id, ride as log
    properties so Logs Insights answers "which model" without a dimension.

    Not behind ``PROMPT_CACHE_OBSERVABILITY_ENABLED``: that switch sheds a
    per-call cost, and this fires only on the calls that are already wrong —
    turning it off would hide under-billing, not save anything.

    Best-effort: never raises.
    """
    emit_emf_metrics(
        _EMF_NAMESPACE,
        metrics={"UnmeteredModelCall": 1},
        properties={
            "modelId": model_id,
            "unmeteredReason": reason,
            "surface": surface,
            "sessionId": session_id,
        },
        units={"UnmeteredModelCall": "Count"},
    )


_MODEL_LIFECYCLE_NAMESPACE = "AgentCoreStack/ModelLifecycle"


def emit_models_needing_retirement(model_ids: list) -> None:
    """Emit ``ModelsNeedingRetirement``: how many models we use need an admin before AWS acts.

    A gauge, not a count of events: every app-api task sends the same number each
    pass, so read it with ``Maximum``. Zero is sent too, which is what clears the
    alarm. The ids ride as a log property. Best-effort: never raises.
    """
    emit_emf_metrics(
        _MODEL_LIFECYCLE_NAMESPACE,
        metrics={"ModelsNeedingRetirement": len(model_ids)},
        properties={"modelIds": list(model_ids)},
        units={"ModelsNeedingRetirement": "Count"},
    )


# Turn-health counts sit with the turn's other time-limit signals, so they read
# beside the latency percentiles rather than among the cache numbers.
_TURN_LATENCY_NAMESPACE = "AgentCoreStack/TurnLatency"


def emit_model_read_timeout(
    model_id: Optional[str],
    phase: str,
    read_timeout_seconds: Optional[int],
    session_id: Optional[str] = None,
) -> None:
    """Emit one ``ModelReadTimeout`` record for a turn a model read timeout ended.

    The model sent nothing for ``RETRY_READ_TIMEOUT`` seconds, so the turn
    failed with no usage recorded: Bedrock bills the input and any thinking,
    and the session row says $0. Prod ran ~5 a day at the old 120s timeout
    with nothing watching. ``phase`` is ``before_stream`` (the response never
    opened) or ``mid_stream`` (it opened, then went silent, as when a model
    thinks without streaming).

    Not behind ``PROMPT_CACHE_OBSERVABILITY_ENABLED``: it fires only on
    failed turns. Best-effort: never raises.
    """
    emit_emf_metrics(
        _TURN_LATENCY_NAMESPACE,
        metrics={"ModelReadTimeout": 1},
        properties={
            "modelId": model_id,
            "readTimeoutPhase": phase,
            "readTimeoutSeconds": read_timeout_seconds,
            "sessionId": session_id,
        },
        units={"ModelReadTimeout": "Count"},
    )


def emit_chat_stream_upstream_dropped(
    reason: str,
    silent_seconds: float,
    session_id: Optional[str] = None,
) -> None:
    """Emit one ``ChatStreamUpstreamDropped`` record when app-api loses a turn's Runtime stream.

    The Runtime-to-app-api hop broke mid-turn: app-api's own read timeout, or
    the connection closed under it. The browser sees a dropped connection and
    the turn is marked ``connection_lost``, with no explained error.
    ``silent_seconds`` is how long the stream had been quiet when it broke,
    which separates an idle cut (an AgentCore or proxy limit on a silent
    stream) from a Runtime that died while streaming. ``reason`` is the httpx
    exception class name.

    Best-effort: never raises.
    """
    emit_emf_metrics(
        _TURN_LATENCY_NAMESPACE,
        metrics={"ChatStreamUpstreamDropped": 1},
        properties={
            "dropReason": reason,
            "silentSeconds": round(silent_seconds, 1),
            "sessionId": session_id,
        },
        units={"ChatStreamUpstreamDropped": "Count"},
    )


def emit_session_cache_rollup(
    session_id: str,
    partial_miss_usd: float,
    partial_miss_count: int = 0,
) -> None:
    """Emit one session's *running* partial-miss waste after a rollup bump.

    The per-call metrics above are fleet sums, which is the wrong shape for
    "one conversation is quietly burning a user's month": $0.43 a turn never
    steps a fleet-wide sum, and the incident that motivated this ran for five
    days without tripping anything. This metric carries the session's
    cumulative ``partialMissUsd`` so an alarm on ``Maximum`` answers "is any
    single session over the line right now", without making ``sessionId`` a
    dimension (unbounded cardinality) — it stays a queryable log property, so
    the alarm says *that* a session crossed and Logs Insights says *which*.

    The value is session-lifetime cumulative, not a trailing 24h window: an
    alarm period of 24h therefore reads as "a session at/over the threshold
    was active in the last day", which is the operational question. It
    resolves on its own once the session goes quiet.

    Callers should skip zero — a metric emitted on every call would be almost
    entirely zeros, and ``Maximum`` over them tells no one anything.

    Best-effort: never raises.
    """
    try:
        record = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": _EMF_NAMESPACE,
                        "Dimensions": [[]],
                        "Metrics": [
                            {"Name": "SessionPartialMissUsd", "Unit": "None"},
                        ],
                    }
                ],
            },
            "SessionPartialMissUsd": round(float(partial_miss_usd or 0.0), 6),
            "sessionId": session_id,
            "sessionPartialMissCount": int(partial_miss_count or 0),
        }
        _emf_logger.info(json.dumps(record, separators=(",", ":")))
    except Exception as e:  # noqa: BLE001 - metrics must never break a request
        logger.debug("Session cache rollup EMF emission skipped: %s", e)
