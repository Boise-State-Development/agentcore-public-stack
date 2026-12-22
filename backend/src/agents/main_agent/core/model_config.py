"""
Model configuration for multi-provider LLM support (Bedrock, OpenAI, Gemini)
"""
import logging
import os
from typing import Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum

from agents.main_agent.config.constants import EnvVars, Defaults
# MantleApiMode and the Mantle param maps live in apis.shared so the API-key
# converse handler (apis/app_api, which can't import agents/) shares one
# implementation of Mantle model construction with the agent factory.
from apis.shared.models.mantle import (
    MantleApiMode,
    MANTLE_CHAT_PARAM_MAP as _MANTLE_CHAT_PARAM_MAP,
    MANTLE_RESPONSES_PARAM_MAP as _MANTLE_RESPONSES_PARAM_MAP,
)
from apis.shared.models.cache_points import bedrock_cache_points_supported as _cache_points_supported_for

logger = logging.getLogger(__name__)

# Anthropic "fine-grained tool streaming" beta. WITHOUT it, Bedrock/Anthropic
# BUFFERS a tool_use block's input JSON and flushes every `input_json_delta`
# in one burst once the block is complete; WITH it, the deltas stream as the
# model generates them. Required for MCP Apps (SEP-1865) progressive
# tool-input rendering — see `ModelConfig.to_bedrock_config`.
_FINE_GRAINED_TOOL_STREAMING_BETA = "fine-grained-tool-streaming-2025-05-14"

# Preserved-thinking binding controls. The 5.5-generation Claude models bind
# each replayed thinking block to the history before it, and accounts that
# enforce the binding (Anthropic: every account created on or after
# 2026-08-31) reject a request whose history changed ahead of a replayed
# block. Keep-recent-turns compaction changes exactly that history.
# `drop_block` makes the API drop the stale blocks instead of answering 400.
#
# Strands' own recovery (1.62+, `BedrockModel._converse`) only retries when
# the request already carries a `thinking` dict, and these models think by
# default without one, so nothing would retry and the turn would fail. We
# therefore set the binding on every request up front.
#
# The same dict also sets `display: "summarized"`. Both models default to
# "omitted", which sends no bytes while they reason: on dev an Opus 5.5 think
# was silent for 30.6 s and a Haiku 5.5 one for 45 s. A long think on a large
# document outlasts the per-read timeout ("Agent force-stopped … Read timed
# out" in prod). Summarized, the longest gap in a 48 s turn was 7.1 s.
#
# Neither field re-writes a cached prefix. Measured on dev 2026-11-06 for
# both models, with signed reasoning already in the history: moving from no
# `thinking` dict to this one, and back, read all ~50K cached tokens and
# wrote none. Replay is unchanged too: the turn after a summarized block
# bills the same input with the summary blanked, so it adds nothing per turn.
#
# Probed on dev (Haiku 5.5 2026-11-03, Opus 5.5 2026-11-06): accepted with the
# beta, and "thinking.adaptive.block_binding: Extra inputs are not permitted"
# without it.
#
# Sonnet 5.5 probed on dev 2026-11-13 (`us.anthropic.claude-sonnet-5-5`):
# the same two answers, and `{type: "disabled"}` 400s ("send between_tools
# instead"), so it thinks by default like the other two. Anthropic's contract
# gives it the same "omitted" default display and history-editing check. A
# second probe the same day, at effort `max` with this binding, did think: the
# call returned a summarized reasoning block (2,348 signature characters).
#
# Fable 5.2 and Mythos 5.2 are on the list from Bedrock's preserved-thinking
# page (re-read 2026-11-14), not a dev probe: dev cannot invoke them until the
# account's data retention mode is `aws_review` (#1845). Both run the
# conversation-prefix check on every account, take `block_binding` through
# `additionalModelRequestFields` with the same beta, think by default with no
# way to disable it, and default to the "omitted" display like the 5.5 models.
#
# Opus 5.6 and Sonnet 5.6 probed on dev 2026-12-22: without this dict, a
# replayed thinking block behind a changed system prompt is a 400 on both
# models (on 5.5 only some accounts enforced it); with it the call succeeds.
# Their summaries arrive after the reasoning ends instead of during it, but
# empty deltas keep the stream moving (largest gap 1.9 s at effort high).
# Bedrock reports every bad request to these two as "The provided request is
# not valid", so no recovery that reads the error text can fire for them.
_THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"
_THINKING_BINDING_DROP_BLOCK = {"prefix_mismatch_behavior": "drop_block"}
_BEDROCK_THINKING_BINDING_MARKERS = (
    "claude-haiku-5-5",
    "claude-opus-5-5",
    "claude-opus-5-6",
    "claude-sonnet-5-5",
    "claude-sonnet-5-6",
    "claude-fable-5-2",
    "claude-mythos-5-2",
)

# Claude Sonnet 5 also thinks by default with display "omitted", but gets only
# the display, not the binding. Prod 2026-11-14: a Sonnet 5 turn's first call
# was silent for 160 s and its second for 600 s, which ended the turn in a
# read timeout. On dev (`us.anthropic.claude-sonnet-5`, effort high, the same
# prompt) a request with no `thinking` dict sent two empty reasoning deltas
# with a 141.8 s gap between them; `{type: "adaptive", display: "summarized"}`
# streamed 1,206 reasoning deltas with a largest gap of 4.4 s. The cache key
# ignores `display` here too: across no dict → summarized → no dict, all
# 6,016 cached tokens were read and none written. The binding is left off
# because replay billing under it has not been measured for this model.
_BEDROCK_SUMMARIZED_DISPLAY_MARKERS = ("claude-sonnet-5",)


class ModelProvider(str, Enum):
    """Supported LLM providers"""
    BEDROCK = "bedrock"
    OPENAI = "openai"
    GEMINI = "gemini"
    # Bedrock Mantle — AWS's OpenAI-compatible inference surface for
    # Bedrock-hosted open-weight models (`bedrock-mantle.<region>.api.aws`).
    # Distinct from BEDROCK because it rides the OpenAI wire protocol with a
    # bearer token, not the Converse API with SigV4. Never auto-detected from
    # model_id — admins set it explicitly on the managed model.
    MANTLE = "mantle"
    # The OpenAI **Responses** API on `bedrock-runtime.<region>.amazonaws.com`
    # — the second OpenAI-compatible Bedrock surface. Same wire protocol and
    # bearer-token auth as MANTLE, different host, IAM and model-id shape
    # (cross-Region inference profiles: `us.` / `global.`).
    #
    # It exists for one reason: GPT-5.6 serves prompt caching ONLY over the
    # Responses API. Routing the same model over Converse (which
    # `bedrock-runtime` also supports) would drop into the BEDROCK path with
    # no caching at all — ~10x the input cost on a long stable prefix.
    # Never auto-detected from model_id; admins set it on the managed model.
    BEDROCK_RESPONSES = "bedrock-responses"


# Canonical param name -> provider-native key path (dot-separated for nested SDK fields).
# A canonical param without an entry here is silently dropped for that provider.
_BEDROCK_PARAM_MAP: Dict[str, str] = {
    "temperature": "temperature",
    "top_p": "top_p",
    # `top_k` and `thinking` aren't part of the Bedrock Converse standard
    # request shape, so Strands routes them through `additional_request_fields`
    # — anything else gets silently dropped by the SDK before hitting AWS.
    "top_k": "additional_request_fields.top_k",
    "max_tokens": "max_tokens",
    "thinking": "additional_request_fields.thinking",
    # `effort` is Anthropic's top-level `output_config.effort`. It isn't on
    # the Bedrock Converse standard shape either, so it rides through
    # `additionalModelRequestFields` like `thinking`/`top_k`. Soft guidance
    # for thinking depth on adaptive models; also tunes overall token spend.
    "effort": "additional_request_fields.output_config.effort",
}

_OPENAI_PARAM_MAP: Dict[str, str] = {
    "temperature": "temperature",
    "top_p": "top_p",
    "max_tokens": "max_tokens",
    "reasoning_effort": "reasoning_effort",
}

# Mantle Chat Completions / Responses param maps (_MANTLE_CHAT_PARAM_MAP,
# _MANTLE_RESPONSES_PARAM_MAP) are imported from apis.shared.models.mantle above.

_GEMINI_PARAM_MAP: Dict[str, str] = {
    "temperature": "temperature",
    "top_p": "top_p",
    "top_k": "top_k",
    "max_tokens": "max_output_tokens",
    "thinking": "thinking_config",
}

# Anthropic rejects these sampling params when extended thinking is enabled.
# Bedrock surfaces the same constraint; Gemini's docs are silent so we keep
# them. Suppression happens in `_apply_canonical_params` before dispatch.
_THINKING_INCOMPATIBLE = {"temperature", "top_p", "top_k"}

# Canonical params whose provider-native value must be a plain int. JSON- and
# DynamoDB-sourced inference params arrive untyped (Dict[str, Any]) and can be
# a float (e.g. 100000.0); the Bedrock Converse SDK rejects a float maxTokens
# with a hard boto3 validation error. Coerce at this single translation
# chokepoint. `thinking` is excluded — `_shape_thinking_value` already int()s it.
_INTEGER_CANONICAL_PARAMS: frozenset[str] = frozenset({"max_tokens", "top_k"})

# Union of every canonical key we know how to translate. Used by the request
# merge step to gate user-supplied keys against an allow-list — admins can
# constrain known params with `supportedParams`, but users shouldn't be able
# to bypass that by inventing keys the admin hasn't seen yet (or that the
# provider mapping starts forwarding in a future release).
KNOWN_CANONICAL_PARAMS: frozenset[str] = frozenset(
    set(_BEDROCK_PARAM_MAP)
    | set(_OPENAI_PARAM_MAP)
    | set(_GEMINI_PARAM_MAP)
    | set(_MANTLE_CHAT_PARAM_MAP)
    | set(_MANTLE_RESPONSES_PARAM_MAP)
)


def _set_nested(target: Dict[str, Any], dotted_path: str, value: Any) -> None:
    """Assign ``value`` into ``target`` at a dot-separated key path."""
    keys = dotted_path.split(".")
    cursor = target
    for key in keys[:-1]:
        cursor = cursor.setdefault(key, {})
    cursor[keys[-1]] = value


# Bedrock model-id substrings whose Anthropic models require (Opus 4.7) or
# recommend (Opus 4.6, Sonnet 4.6, Mythos) adaptive thinking. On these,
# `{type: "enabled", budget_tokens: N}` is rejected (4.7) or deprecated; the
# shape is `{type: "adaptive"}` and depth is governed by the `effort` param.
# Substring match — real ids are inference-profile-prefixed and date-stamped
# (e.g. `us.anthropic.claude-opus-4-7-20XXXXXX-v1:0`). Unknown ids fall back
# to the legacy enabled shape, which is the safe default for older models.
_BEDROCK_ADAPTIVE_THINKING_MARKERS = (
    "claude-opus-4-7",
    "claude-opus-4-6",
    "claude-sonnet-4-6",
    "claude-mythos",
    # Probed 2026-11-03: `{type: "enabled", budget_tokens}` 400s with
    # "thinking.type.enabled is not supported for this model".
    "claude-haiku-5-5",
    # Adaptive is always on; no curated row declares `thinking`, so this only
    # shapes an admin-set budget the way Haiku 5.5's is shaped.
    "claude-opus-5-5",
    # Same as Opus 5.5: `budget_tokens` is a 400 on this model.
    "claude-sonnet-5-5",
    # Thinking can't be turned off on either: `disabled` and `between_tools`
    # are both 400s (probed 2026-12-22).
    "claude-opus-5-6",
    "claude-sonnet-5-6",
    # Always thinks; `{type: "enabled", budget_tokens}` and `disabled` are
    # both 400s (card). Mythos 5.2 is already covered by "claude-mythos".
    "claude-fable-5-2",
)


def _bedrock_uses_adaptive_thinking(model_id: Optional[str]) -> bool:
    """True when the Bedrock model id requires/recommends adaptive thinking."""
    mid = (model_id or "").lower()
    return any(marker in mid for marker in _BEDROCK_ADAPTIVE_THINKING_MARKERS)


#: How a model bills the signed ``reasoningContent`` blocks replayed in history.
#: Measured on dev 2026-11-11 with direct Converse calls (reasoning present vs
#: stripped, everything else identical), at the thinking config each model's
#: turns run under:
#:
#: - ``"bound"`` — Haiku 5.5, Opus 5.5, Sonnet 5.5, Opus 5.6 and Sonnet 5.6
#:   (5.6 measured 2026-12-22 with the same result; Sonnet 5.5 measured 2026-11-13:
#:   the replayed block billed 706 input tokens with the system prompt
#:   unchanged and 0 once it changed) with the ``drop_block`` binding
#:   (``_apply_thinking_binding``): a block is billed, on every later turn,
#:   while the system prompt and the history ahead of it are byte-identical to
#:   when it was produced; once either changes (a compaction cut prepends the
#:   summary to the first retained message) it is dropped and bills 0. A
#:   thinking-only block (output cap hit while thinking) behaves the same.
#:   Fable 5.2 and Mythos 5.2 are listed here by contract, not measurement:
#:   they run the same prefix check, and dev cannot invoke them yet.
#: - ``"preserved"`` — the other adaptive models (Sonnet 4.6, Opus 4.7): every
#:   signed block is billed, whatever changed ahead of it.
#: - ``"stripped"`` — budget ("enabled") thinking (Haiku 4.5): a block from an
#:   earlier turn bills 0; only the turn in flight's own blocks are input.
#: - ``"text"`` — not an Anthropic model: Strands drops signed blocks for these
#:   (``BedrockModel._rejects_reasoning_block``) and sends unsigned text as is.
REASONING_REPLAY_BOUND = "bound"
REASONING_REPLAY_PRESERVED = "preserved"
REASONING_REPLAY_STRIPPED = "stripped"
REASONING_REPLAY_TEXT = "text"


def reasoning_replay_mode(model_id: Optional[str]) -> str:
    """How ``model_id`` bills replayed reasoning; see ``REASONING_REPLAY_BOUND``."""
    mid = (model_id or "").lower()
    if any(marker in mid for marker in _BEDROCK_THINKING_BINDING_MARKERS):
        return REASONING_REPLAY_BOUND
    if _bedrock_uses_adaptive_thinking(mid):
        return REASONING_REPLAY_PRESERVED
    if "anthropic" in mid or "claude" in mid:
        return REASONING_REPLAY_STRIPPED
    return REASONING_REPLAY_TEXT


def _apply_thinking_binding(config: Dict[str, Any], model_id: Optional[str]) -> None:
    """Ask a listed model (5.5 generation on) to drop stale replayed thinking blocks
    and to stream its reasoning.

    These models think by default, so a request that names no ``thinking``
    gets ``{type: "adaptive"}`` (what they would do anyway) with ``display:
    "summarized"`` unless the config names a display, plus the ``drop_block``
    binding and its beta. A thinking config that is disabled, not adaptive,
    or already carries a ``block_binding`` is left as written. See
    ``_BEDROCK_THINKING_BINDING_MARKERS``.
    """
    mid = (model_id or "").lower()
    if not any(marker in mid for marker in _BEDROCK_THINKING_BINDING_MARKERS):
        _apply_summarized_display(config, mid)
        return
    arf = config.setdefault("additional_request_fields", {})
    thinking = arf.get("thinking", {"type": "adaptive"})
    if not isinstance(thinking, dict) or thinking.get("type") != "adaptive" or "block_binding" in thinking:
        return
    shaped = dict(thinking)
    shaped.setdefault("display", "summarized")
    shaped["block_binding"] = dict(_THINKING_BINDING_DROP_BLOCK)
    arf["thinking"] = shaped
    betas = list(arf.get("anthropic_beta") or [])
    if _THINKING_BINDING_BETA not in betas:
        betas.append(_THINKING_BINDING_BETA)
    arf["anthropic_beta"] = betas


def _apply_summarized_display(config: Dict[str, Any], mid: str) -> None:
    """Ask a model in ``_BEDROCK_SUMMARIZED_DISPLAY_MARKERS`` to stream its
    reasoning. A request that names no ``thinking`` gets ``{type: "adaptive",
    display: "summarized"}``, and an adaptive dict without a display gets
    ``display: "summarized"``. Anything else is left as written. The caller
    has already routed the binding models away, so ``claude-sonnet-5`` here
    never means Sonnet 5.5 or 5.6."""
    if not any(marker in mid for marker in _BEDROCK_SUMMARIZED_DISPLAY_MARKERS):
        return
    arf = config.get("additional_request_fields") or {}
    thinking = arf.get("thinking", {"type": "adaptive"})
    if not isinstance(thinking, dict) or thinking.get("type") != "adaptive" or "display" in thinking:
        return
    config.setdefault("additional_request_fields", arf)["thinking"] = {**thinking, "display": "summarized"}


def _shape_thinking_value(
    provider_label: str, value: Any, model_id: Optional[str] = None
) -> Any:
    """Wrap a canonical ``thinking`` value into the provider-native object.

    The canonical value is an ``int`` budget (>= 1024), or falsy / 0 to disable.
    On Bedrock, older Anthropic models take ``{type: "enabled", budget_tokens}``;
    Opus 4.6/4.7 and Sonnet 4.6 require ``{type: "adaptive"}`` instead (Opus 4.7
    rejects ``enabled`` with a 400). For adaptive models the int budget only
    signals "thinking on" — depth is controlled by the separate ``effort``
    param — and we set ``display: "summarized"`` so the reasoning trace the
    UI renders isn't blank (Opus 4.7 defaults ``display`` to ``"omitted"``).
    Gemini wants ``{thinking_budget}``. Anything that's already a dict (admin
    pasting raw SDK shape) is passed through verbatim.
    """
    if isinstance(value, dict):
        return value
    if not value:
        return None
    if provider_label == "bedrock":
        if _bedrock_uses_adaptive_thinking(model_id):
            return {"type": "adaptive", "display": "summarized"}
        return {"type": "enabled", "budget_tokens": int(value)}
    if provider_label == "gemini":
        return {"thinking_budget": int(value)}
    return value


def _apply_canonical_params(
    target: Dict[str, Any],
    canonical_params: Dict[str, Any],
    provider_map: Dict[str, str],
    provider_label: str,
    model_id: Optional[str] = None,
) -> None:
    """Translate canonical inference params into provider-native shape.

    Unsupported params are dropped with a warning so callers can layer admin
    defaults plus user overrides without worrying about provider quirks.
    Sampling params that conflict with extended thinking are also dropped
    (Anthropic rejects ``temperature``/``top_p``/``top_k`` while thinking is on).
    """
    thinking_value = canonical_params.get("thinking")
    thinking_enabled = bool(thinking_value) and provider_map.get("thinking") is not None

    for name, value in canonical_params.items():
        if value is None:
            continue
        if thinking_enabled and name in _THINKING_INCOMPATIBLE:
            logger.debug(
                "Dropping '%s' for provider %s because extended thinking is enabled",
                name,
                provider_label,
            )
            continue
        native_path = provider_map.get(name)
        if native_path is None:
            logger.debug(
                "Dropping unsupported inference param '%s' for provider %s",
                name,
                provider_label,
            )
            continue
        if name == "thinking":
            shaped = _shape_thinking_value(provider_label, value, model_id)
            if shaped is None:
                continue
            value = shaped
        elif (
            name in _INTEGER_CANONICAL_PARAMS
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
        ):
            value = int(value)
        _set_nested(target, native_path, value)


@dataclass
class RetryConfig:
    """Configuration for model invocation retry behavior.

    The agent's retry strategy (``TransientModelRetryStrategy``) is the only
    retry layer, for every provider. The transport underneath makes a single
    attempt: botocore is configured with ``max_attempts=1`` and the OpenAI
    client with ``max_retries=0``. They used to retry on their own as well,
    and the layers multiplied: up to 3 botocore x 4 SDK = 12 Bedrock calls
    per invocation. Now a call is tried at most ``sdk_max_attempts`` times.

    When all retries are exhausted, the exception propagates to StreamCoordinator
    which streams it to the client as a conversational error message.

    Can be loaded from environment variables or passed directly.
    """
    # Transport timeouts (botocore). Retries happen only in the SDK layer.
    connect_timeout: int = 5            # Seconds to wait for connection
    # Longest gap between bytes from Bedrock. A model whose thinking isn't
    # streamed sends nothing while it reasons (the API's default display is
    # "omitted"; `_apply_thinking_binding` asks the Claude 5.x models for
    # "summarized"), so this is the longest such a model may reason silently. 600s matches
    # Claude Code's default API timeout. Must stay below app-api's proxy read
    # timeout (`_PROXY_READ_TIMEOUT_SECONDS`, 660s), or the proxy drops the
    # stream first and the user gets a lost connection instead of an
    # explained error (`test_read_timeout_budget.py`). Never retried, for the
    # same reason (`retry_strategy.is_transient_bedrock_fault`).
    read_timeout: int = 600

    # SDK layer (agent event loop) — the only retry layer
    # Backoff sequence with defaults: 2s, 4s, 8s (3 retries before giving up)
    # Total worst-case wait: ~14s — fast enough for conversational UX
    sdk_max_attempts: int = 4           # Total attempts including initial call
    sdk_initial_delay: float = 2.0      # Seconds before first retry, doubles each retry
    sdk_max_delay: float = 16.0         # Cap on exponential backoff

    @classmethod
    def from_env(cls) -> "RetryConfig":
        """Load configuration from environment variables.

        Environment variables (all optional, defaults shown):
            RETRY_CONNECT_TIMEOUT=5
            RETRY_READ_TIMEOUT=600
            RETRY_SDK_MAX_ATTEMPTS=4
            RETRY_SDK_INITIAL_DELAY=2.0
            RETRY_SDK_MAX_DELAY=16.0
        """
        return cls(
            connect_timeout=int(os.environ.get(EnvVars.RETRY_CONNECT_TIMEOUT, str(Defaults.RETRY_CONNECT_TIMEOUT))),
            read_timeout=int(os.environ.get(EnvVars.RETRY_READ_TIMEOUT, str(Defaults.RETRY_READ_TIMEOUT))),
            sdk_max_attempts=int(os.environ.get(EnvVars.RETRY_SDK_MAX_ATTEMPTS, str(Defaults.RETRY_SDK_MAX_ATTEMPTS))),
            sdk_initial_delay=float(os.environ.get(EnvVars.RETRY_SDK_INITIAL_DELAY, str(Defaults.RETRY_SDK_INITIAL_DELAY))),
            sdk_max_delay=float(os.environ.get(EnvVars.RETRY_SDK_MAX_DELAY, str(Defaults.RETRY_SDK_MAX_DELAY))),
        )


# Bedrock's long cache TTL. Only "1h" is a change from the default; anything
# else (unset, "5m", garbage) means "today's shape" — no ttl key on any point,
# which is what keeps the static prefix bytes identical across the flip.
LONG_CACHE_TTL = "1h"


def static_prefix_cache_ttl() -> Optional[str]:
    """The long TTL to put on the tools + system cachePoints, or ``None``.

    Read from ``AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL`` at agent
    construction (a cached agent keeps the arm it was built under). See
    docs/specs/compaction-model-relative-thresholds.md §3.6 PR-5 for the
    economics: 2x write premium on the static segments in exchange for
    reading them, rather than re-writing them, on every 5–60 minute pause.
    """
    raw = os.environ.get(EnvVars.PROMPT_CACHE_STATIC_PREFIX_TTL, "").strip().lower()
    return LONG_CACHE_TTL if raw == LONG_CACHE_TTL else None


def normalize_static_prefix_ttl(value: Optional[str]) -> Optional[str]:
    """``"1h"`` for the literal long TTL, ``None`` for anything else.

    The per-agent counterpart of :func:`static_prefix_cache_ttl`: a quiet
    watcher whose next run lands inside the hour asks for it on its own agent
    (``docs/specs/quiet-watcher.md`` §6.2), so it never touches an interactive
    turn's bytes.
    """
    if isinstance(value, str) and value.strip().lower() == LONG_CACHE_TTL:
        return LONG_CACHE_TTL
    return None


@dataclass
class ModelConfig:
    """Configuration for multi-provider LLM models.

    Inference params (temperature, top_p, max_tokens, thinking, ...) live in
    ``inference_params`` keyed by canonical name. They're translated into the
    provider-native shape inside ``to_<provider>_config()``. An empty dict
    means "send no inference params" — Anthropic recommends this for newer
    Opus models that reject ``temperature`` outright.
    """
    model_id: str = Defaults.MODEL_ID
    # Prompt caching, one platform-wide flag whose wiring is per provider
    # (issue #642). It only changes requests on the Bedrock Converse path:
    #
    # - bedrock: turns the three cachePoints (tools, system, last user
    #   message) and the memory-context cachePoint on or off.
    # - bedrock-responses: ignored. The transport's per-model rules decide
    #   (apis.shared.models.bedrock_responses): Kimi K3 always sends explicit
    #   controls, GPT-5.6 sends them only under
    #   BEDROCK_RESPONSES_EXPLICIT_CACHE_ENABLED, GPT-6.2 moves its system
    #   prompt into a developer message, and the rest send nothing. The admin
    #   form forces supportsCaching on here, and the cache-status classifiers
    #   read the same per-model rules, so honoring a False would split them.
    # - mantle, openai, gemini: sends nothing either way. These providers
    #   cache implicitly, server-side, where the model supports it, and we
    #   cannot turn that off.
    #
    # Pricing is separate. The managed model's supportsCaching and cache
    # rates decide how cached tokens are priced, whatever this flag says.
    caching_enabled: bool = Defaults.CACHING_ENABLED
    provider: ModelProvider = ModelProvider.BEDROCK
    inference_params: Dict[str, Any] = field(default_factory=dict)
    retry_config: Optional[RetryConfig] = None
    # Bedrock Mantle: which OpenAI-compatible API the model speaks (Chat
    # Completions vs Responses). Only consulted on the MANTLE provider path,
    # where the factory uses it to pick OpenAIModel vs OpenAIResponsesModel.
    mantle_api_mode: MantleApiMode = MantleApiMode.CHAT_COMPLETIONS
    # Optional AWS region override for an OpenAI-compatible Bedrock endpoint.
    # ``None`` -> the agent's AWS_REGION. Lets a model pin inference to the
    # region where it's hosted (e.g. openai.gpt-5.x in us-east-1) independent
    # of where the app runs. Drives both the base URL and the region the
    # bearer token is signed for, on BOTH OpenAI-compatible surfaces — Mantle
    # (via bedrock_mantle_config) and bedrock-runtime Responses.
    #
    # The attribute name is historical: Mantle was the only such surface when
    # it was added. The wire/persisted field is already the transport-neutral
    # `region`, so only this Python name lags.
    mantle_region: Optional[str] = None
    # The catalog row declares TEXT input only. The factory then shows the
    # model its history through `text_only_input`, which replaces image,
    # document and video blocks with text. Not a cache-key element: it is a
    # function of `model_id`, which already is.
    text_only: bool = False
    # A 1h TTL on the tools + system cachePoints for THIS agent only, whatever
    # the deployment-wide AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL says. Set
    # only for a quiet watcher whose cadence returns inside the hour
    # (quiet-watcher spec §6.2); every other agent leaves it None and sends
    # exactly the bytes it always has.
    static_prefix_ttl: Optional[str] = None

    def get_provider(self) -> ModelProvider:
        """
        Detect provider from model_id if not explicitly set

        Returns:
            ModelProvider: Detected or configured provider
        """
        # Auto-detect from model_id patterns
        model_lower = self.model_id.lower()

        # Check if provider was explicitly set (not default)
        # If provider is set to non-Bedrock, return it immediately
        if self.provider != ModelProvider.BEDROCK:
            return self.provider

        # If provider is Bedrock (default), check if we should auto-detect
        if model_lower.startswith("gpt-") or model_lower.startswith("o1-"):
            return ModelProvider.OPENAI
        elif model_lower.startswith("gemini-"):
            return ModelProvider.GEMINI
        elif "anthropic" in model_lower or "claude" in model_lower:
            return ModelProvider.BEDROCK

        # Default to configured provider
        return self.provider

    def long_ttl_static_prefix(self) -> bool:
        """True when this model's tools + system cachePoints carry the 1h TTL.

        The cost path uses it to bill the static segment's cache writes at
        Bedrock's 1h premium (2x base) instead of the 5m one (1.25x) — the
        correction that keeps the experiment arm's own cost rows honest.
        """
        return bool(self.caching_enabled and self.bedrock_cache_points_supported() and self.effective_static_prefix_ttl())

    def effective_static_prefix_ttl(self) -> Optional[str]:
        """The long TTL this agent's static cachePoints carry, or ``None``.

        This agent's own ``static_prefix_ttl`` first, then the deployment-wide
        experiment arm. Says nothing about whether the model takes cache points;
        callers combine it with :meth:`bedrock_cache_points_supported`.
        """
        return normalize_static_prefix_ttl(self.static_prefix_ttl) or static_prefix_cache_ttl()

    def bedrock_cache_points_supported(self) -> bool:
        """Whether a hand-placed Bedrock system cachePoint may be sent.

        Agrees with Strands' ``BedrockModel._cache_strategy`` on every id we
        curate, but is no longer the same test. Since strands-agents 1.63.0,
        ``"auto"`` reads ``model_info.capabilities.prompt_caching`` from the
        SDK's bundled ``model_info.json`` and keeps the claude/anthropic name
        test only for ids the data does not list. Every curated Claude id is
        listed as ``cache_points``, and Nova, the hosted OpenAI family, Qwen
        and Kimi resolve to no strategy, so the two still agree; they would
        part if upstream lists a non-Claude Converse model as
        ``cache_points`` (the message point would appear while this keeps
        the system and tools points off). What it is load-bearing FOR is the
        system cachePoint that
        ``AgentFactory.create_agent`` places — the one explicit point in this
        codebase upstream will not filter for us. ``format_request`` copies
        ``system_prompt_content`` verbatim and
        ``_apply_system_cache_ttl`` only ever rewrites a TTL, never removes a
        point, so a point placed on a model that cannot cache reaches Bedrock
        and the call fails with **AccessDeniedException**. The model-family
        test and that measurement live in
        ``apis.shared.models.cache_points``, which the api-converse route
        reads too.

        It is also passed as ``tools_ttl``, where since strands-agents 1.55.0
        it is belt-and-braces rather than load-bearing:
        ``_build_tools_cache_point`` applies the same
        ``_cache_strategy != "anthropic"`` test itself (bedrock.py:680 in 1.63.0), so
        True and False emit byte-identical requests on a non-Anthropic model.
        Kept as the single predicate both points read, so the two can never
        disagree about which models get an explicit point.

        ⚠️ This is deliberately NARROWER than "which Bedrock models support
        prompt caching" — it tracks what *Strands* recognizes, not what
        *Bedrock* accepts, and the two have already diverged. Nova Micro
        accepts a system cachePoint and honors it (7,203 input tokens -> 2,
        with 7,201 cache-written, same live probe) and this predicate denies
        it. Widening it means widening past upstream's ``_cache_strategy``, so
        re-measure with ``scripts/probe_bedrock_cache_point_support.py`` first
        and widen the tools point in the same change.
        """
        return (
            self.caching_enabled
            # Redundant with the family test below rather than an independent
            # condition: get_provider() returns BEDROCK for any claude/anthropic
            # id regardless of the configured provider. Kept as documentation of
            # the surface this gates — the Converse path, not Mantle/Responses.
            and self.get_provider() == ModelProvider.BEDROCK
            and _cache_points_supported_for(self.model_id)
        )

    def to_bedrock_config(self) -> Dict[str, Any]:
        """Convert to BedrockModel kwargs, translating canonical inference params.

        With ``agent_build_shared_session_enabled`` (default on) the model is
        built on the process-wide boto3 session instead of the fresh
        ``boto3.Session()`` Strands would otherwise construct (and re-parse
        the bedrock-runtime model on). Nothing here reaches the prompt.
        """
        config: Dict[str, Any] = {"model_id": self.model_id}

        from apis.shared.feature_flags import agent_build_shared_session_enabled

        if agent_build_shared_session_enabled():
            from apis.shared.aws_clients import shared_boto_session

            # Never alongside `region_name`: BedrockModel.__init__ raises when
            # both are given (strands-agents 1.55.0). This config sets no
            # region either way; the session resolves it from the
            # environment exactly as Strands' own fresh session would.
            config["boto_session"] = shared_boto_session()
        _apply_canonical_params(
            config, self.inference_params, _BEDROCK_PARAM_MAP, "bedrock", self.model_id
        )
        # Our catalog owns maxTokens; an explicit None opts out of the default
        # strands-agents 1.63.0 fills in when the key is absent (#5645,
        # resolve_max_tokens: the model's output limit from its bundled
        # model_info.json). That data is not safe to send: it gives Claude
        # Sonnet 4.6 128,000, and the Bedrock model card says 64K, so a
        # turn reaching here without a catalog max_tokens would 400. Unset,
        # maxTokens is omitted exactly as before 1.63.0, and Converse
        # documents the omitted default as "the maximum allowed value for the
        # model" — the right ceiling, from the one source that knows it.
        config.setdefault("max_tokens", None)
        _apply_thinking_binding(config, self.model_id)

        # Native Bedrock CountTokens is available to this model — the
        # foundation for per-call context attribution (decomposing the
        # otherwise-aggregate inputTokens into system / tools / messages via the
        # CountTokens differential). The runtime-role IAM grant landed in #428.
        # Strands' pre-call estimate stays the heuristic regardless: the
        # factory builds the model with `native_projection=False`, so no count
        # ever sits in front of a model call (see bedrock_count_tokens.py).
        # Not every model supports the API — Claude Sonnet 5's base id is
        # rejected as unsupported — and the count falls back to the heuristic
        # and caches the skip when a model AccessDenies or doesn't support
        # counting, so this is safe to set unconditionally on the Bedrock
        # path. The attribution hook reads that skip
        # (`token_count_is_authoritative`) and records nothing rather than a
        # heuristic split.
        config["use_native_token_count"] = True

        # Bedrock prompt caching — three cachePoints per request (Bedrock
        # allows max 4; nothing else in this codebase adds one, see the
        # position test in tests/agents/main_agent/core/test_bedrock_cache_points.py):
        #
        #   1. toolConfig tail   — CacheConfig(tools_ttl=True) (_build_tools_cache_point)
        #   2. system tail       — SystemContentBlock list built by
        #                          AgentFactory.create_agent (the deprecated
        #                          cache_prompt config key is NOT used)
        #   3. last user message — CacheConfig(strategy="auto"), which places
        #                          exactly ONE message-level point and strips
        #                          any others (_inject_cache_point). It does
        #                          not touch the system/tools points.
        #
        # The tools+system points make a message-level lookup miss cost a
        # cache READ of the stable prefix instead of a full re-write at the
        # cache-write premium. There is no flat per-MTok figure for that
        # premium: it is 1.25x the model's OWN base input rate, so price it
        # against the model in play ($1.375/MTok on our default Haiku 4.5,
        # $4.125 on Sonnet 4.6) — see the prompt-cache contract in CLAUDE.md,
        # which is the single place that rule is maintained.
        # One proven miss mode is structural:
        # Anthropic's cache lookback checks only ~20 content blocks behind
        # the breakpoint, so a wide parallel tool fan-out (e.g. 18 parallel
        # calls = ~38 new blocks) pushes the previous checkpoint out of range
        # and forces a full re-write (prod session aecd387d: cacheRead=0,
        # cacheWrite=134k mid-turn). With separate tools/system points the
        # ~28k-token static prefix still reads from cache on those turns.
        #
        # For a model whose id Strands doesn't recognize as cache-capable,
        # auto strategy logs a warning and no-ops. The tools point is filtered
        # by upstream on the same test as of 1.55.0, but a hand-placed SYSTEM
        # point is passed through verbatim and Bedrock answers
        # AccessDeniedException — so both read
        # bedrock_cache_points_supported(), which is where that asymmetry and
        # its live measurement are documented. Requires strands-agents>=1.48.0: a
        # cachePoint trailing a non-PDF `document` attachment is rejected by
        # Bedrock's Anthropic adapter with "ValidationException ...
        # content.N.type: Field required" (agent force-stop on any turn with a
        # txt/docx/csv attachment; upstream issue #1966). 1.48.0 inserts the
        # cachePoint before the first non-PDF document instead, and skips the
        # cache point entirely (uncached turn, not an error) when a non-PDF
        # document is the first content block. Cache hits are user-visible in
        # the cost/context badge the moment this is on.
        # See: https://github.com/strands-agents/sdk-python/issues/1966
        # tools_ttl replaces the model-level cache_tools key, deprecated in
        # strands-agents 1.55.0 (_warn_on_deprecated_cache_tools). The emitted
        # block is byte-identical either way, which matters because it is the
        # tail of the cached prefix: with cache_config.ttl unset,
        # _build_tools_cache_point resolves ttl to None for tools_ttl=True
        # exactly as _build_deprecated_cache_tools_point did for
        # cache_tools="default", so both emit {"cachePoint": {"type": "default"}}
        # with no ttl key. False (not None) on the unsupported branch pins the
        # off state explicitly rather than falling back through the deprecated
        # key. Since cache_config.ttl stays unset, _apply_system_cache_ttl is
        # also a no-op — it only rewrites a TTL-less cache point when one is
        # configured.
        #
        # system_prompt_ttl keeps its 1.55 default of True, which appends a
        # system cachePoint via _should_cache_system. That is inert on every
        # path here: the guard is `not any("cachePoint" in block ...)`, and
        # AgentFactory.create_agent already appends its own whenever
        # bedrock_cache_points_supported() — the same predicate, so the two
        # can't disagree. It stays on as the safety net for a system prompt
        # that reaches Bedrock without going through that factory.
        if self.caching_enabled:
            from strands.models import CacheConfig

            # PR-5 (thresholds spec §3.6): an explicit "1h" on the two STATIC
            # points only. system_prompt_ttl as a string is "honored as
            # written" by _apply_system_cache_ttl, which rewrites the TTL on
            # the hand-placed, TTL-less system point AgentFactory places;
            # tools_ttl as a string sets the tools point's own TTL. The
            # message-level auto point carries no ttl (cache_config.ttl stays
            # unset) and so stays at 5m — tools(1h) → system(1h) → messages(5m)
            # is the non-increasing order Bedrock requires. Off (the default)
            # emits exactly today's bytes.
            supported = self.bedrock_cache_points_supported()
            long_ttl = self.effective_static_prefix_ttl() if supported else None
            config["cache_config"] = CacheConfig(
                strategy="auto",
                system_prompt_ttl=long_ttl or True,
                tools_ttl=(long_ttl or True) if supported else False,
            )

        if self.retry_config:
            from botocore.config import Config as BotocoreConfig
            config["boto_client_config"] = BotocoreConfig(
                # One attempt: TransientModelRetryStrategy is the only
                # retry layer, so botocore retrying too would multiply them.
                retries={"max_attempts": 1, "mode": "standard"},
                connect_timeout=self.retry_config.connect_timeout,
                read_timeout=self.retry_config.read_timeout,
            )

        # MCP Apps (SEP-1865) progressive tool-input streaming. By default
        # Bedrock/Anthropic buffers a tool_use block's input JSON and flushes
        # every `input_json_delta` in one burst once the block is complete —
        # verified directly against `converse_stream`: a ~5.6KB `create_view`
        # input arrives as a single ~1s burst after ~10s of silence, which
        # defeats an App that renders progressively as arguments arrive (the
        # camera tour flashes all at once). Anthropic's fine-grained tool
        # streaming beta emits the input deltas as the model generates them
        # (same input verified spread evenly over ~8s), so the host's
        # `ui_tool_input_partial` relay flows in true real time. Scoped to
        # Bedrock Anthropic (Claude) models and gated on the MCP Apps host
        # flag — the only feature that needs it — so opted-out environments
        # keep Anthropic's default JSON-validated tool input. Merge into any
        # existing `additional_request_fields` (thinking/top_k/effort) rather
        # than clobbering it.
        if "claude" in self.model_id.lower():
            from agents.main_agent.integrations.mcp_apps import (
                is_mcp_apps_host_enabled,
            )

            if is_mcp_apps_host_enabled():
                arf = config.setdefault("additional_request_fields", {})
                betas = list(arf.get("anthropic_beta") or [])
                if _FINE_GRAINED_TOOL_STREAMING_BETA not in betas:
                    betas.append(_FINE_GRAINED_TOOL_STREAMING_BETA)
                arf["anthropic_beta"] = betas

        return config

    def to_openai_config(self) -> Dict[str, Any]:
        """Convert to OpenAIModel kwargs, translating canonical inference params."""
        params: Dict[str, Any] = {}
        _apply_canonical_params(
            params, self.inference_params, _OPENAI_PARAM_MAP, "openai", self.model_id
        )
        config: Dict[str, Any] = {"model_id": self.model_id}
        if params:
            config["params"] = params
        return config

    def to_mantle_config(self) -> Dict[str, Any]:
        """Convert to OpenAI-compatible kwargs for Bedrock Mantle.

        Mantle is OpenAI-wire-compatible, so the output feeds either Strands'
        ``OpenAIModel`` (Chat Completions) or ``OpenAIResponsesModel`` (Responses
        API) — the factory picks the class from ``mantle_api_mode`` and supplies
        the client (base_url + bearer token) via ``bedrock_mantle_config``. The
        two APIs use different native param names, so the param map is selected
        by mode here.
        """
        param_map = (
            _MANTLE_RESPONSES_PARAM_MAP
            if self.mantle_api_mode == MantleApiMode.RESPONSES
            else _MANTLE_CHAT_PARAM_MAP
        )
        params: Dict[str, Any] = {}
        _apply_canonical_params(
            params, self.inference_params, param_map, "mantle", self.model_id
        )
        config: Dict[str, Any] = {"model_id": self.model_id}
        if params:
            config["params"] = params
        return config

    def to_bedrock_responses_config(self) -> Dict[str, Any]:
        """Convert to OpenAI Responses kwargs for the bedrock-runtime surface.

        The Responses API's native param names are the same ones Mantle-Responses
        uses — they belong to the API, not the transport — so the map is shared.
        The builder supplies the client (base_url + per-request bearer token)
        via ``client_args``; see ``apis.shared.models.bedrock_responses``.
        """
        params: Dict[str, Any] = {}
        _apply_canonical_params(
            params,
            self.inference_params,
            _MANTLE_RESPONSES_PARAM_MAP,
            "bedrock-responses",
            self.model_id,
        )
        config: Dict[str, Any] = {"model_id": self.model_id}
        if params:
            config["params"] = params
        return config

    def to_gemini_config(self) -> Dict[str, Any]:
        """Convert to GeminiModel kwargs, translating canonical inference params."""
        params: Dict[str, Any] = {}
        _apply_canonical_params(
            params, self.inference_params, _GEMINI_PARAM_MAP, "gemini", self.model_id
        )
        config: Dict[str, Any] = {"model_id": self.model_id}
        if params:
            config["params"] = params
        return config

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict (for logging / debug)."""
        return {
            "model_id": self.model_id,
            "caching_enabled": self.caching_enabled,
            "provider": self.get_provider().value,
            "inference_params": dict(self.inference_params),
            "mantle_api_mode": self.mantle_api_mode.value,
            "mantle_region": self.mantle_region,
            "text_only": self.text_only,
        }

    @classmethod
    def from_params(
        cls,
        model_id: Optional[str] = None,
        caching_enabled: Optional[bool] = None,
        provider: Optional[str] = None,
        inference_params: Optional[Dict[str, Any]] = None,
        mantle_api_mode: Optional[str] = None,
        mantle_region: Optional[str] = None,
        text_only: bool = False,
        static_prefix_ttl: Optional[str] = None,
    ) -> "ModelConfig":
        """Create ModelConfig from optional parameters.

        Args:
            model_id: Model ID (provider-specific format)
            caching_enabled: Prompt caching flag. Changes requests on the
                Bedrock Converse path only; see the ``caching_enabled`` field.
            provider: Provider name ("bedrock", "openai", "gemini", "mantle",
                or "bedrock-responses")
            inference_params: Canonical-name -> value map (temperature, top_p,
                max_tokens, thinking, ...). Each provider's translation table
                drops unsupported keys silently.
            mantle_api_mode: Bedrock Mantle API surface ("chat" or "responses").
                Only consulted on the MANTLE provider path; unknown/empty falls
                back to Chat Completions.
            mantle_region: Bedrock Mantle region override. Only consulted on the
                MANTLE provider path; ``None`` falls back to the agent's region.
            text_only: The model's catalog row declares TEXT input only.
            static_prefix_ttl: ``"1h"`` puts the long TTL on this agent's tools
                and system cachePoints; anything else leaves them as they are.
        """
        provider_enum = ModelProvider.BEDROCK
        if provider:
            try:
                provider_enum = ModelProvider(provider.lower())
            except ValueError:
                pass  # Invalid provider, fall back to default + auto-detect via model_id

        api_mode = MantleApiMode.CHAT_COMPLETIONS
        if mantle_api_mode:
            try:
                api_mode = MantleApiMode(mantle_api_mode.lower())
            except ValueError:
                pass  # Unknown mode -> chat completions (the Mantle default)

        return cls(
            model_id=model_id or cls.model_id,
            caching_enabled=caching_enabled if caching_enabled is not None else cls.caching_enabled,
            provider=provider_enum,
            inference_params=dict(inference_params) if inference_params else {},
            mantle_api_mode=api_mode,
            mantle_region=mantle_region,
            text_only=text_only,
            static_prefix_ttl=normalize_static_prefix_ttl(static_prefix_ttl),
        )
