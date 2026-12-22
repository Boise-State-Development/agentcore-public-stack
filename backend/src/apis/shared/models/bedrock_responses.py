"""Shared ``bedrock-runtime`` OpenAI Responses model construction.

The second OpenAI-compatible Bedrock surface, alongside Bedrock Mantle
(:mod:`apis.shared.models.mantle`). Both speak the OpenAI wire protocol with a
short-term bearer token; they differ in host, IAM, model-id shape and — the
reason this module exists — **prompt caching**.

Why this transport at all
-------------------------

GPT-5.6 supports prompt caching only on the **Responses API**, on either
endpoint. Converse is the tempting path — it drops into the existing
``BedrockModel`` plumbing with SigV4 and no new auth — and it is the one path
with *zero* caching. At Sol's published rates a ~30k stable prefix costs
~$0.13/turn on Converse against ~$0.013 on a Responses cache hit.

``bedrock-runtime`` over Mantle-Responses because it adds CRIS, invocation
logging, CloudWatch metrics and Cost Explorer itemization, and Global CRIS is
cheaper for this family. We give up server-side tool use (unused) and In-Region
inference (not offered here for this model anyway).

How it differs from the Mantle builder
--------------------------------------

Strands' ``bedrock_mantle_config`` hardcodes the Mantle host
(``models/_openai_bedrock.py``) and *rejects* a caller-supplied ``base_url`` /
``api_key`` when set, so pointing at ``bedrock-runtime`` means not using that
config at all — plain ``client_args`` instead.

That trade has one consequence worth naming: ``bedrock_mantle_config`` re-mints
its bearer token per request, while a static ``api_key`` in ``client_args``
freezes at construction. Our microVMs live 18-50 minutes against a 12-hour
token cap, so a frozen token would work *by luck*. :func:`build_bedrock_responses_model`
instead returns a subclass overriding ``_resolve_client_args()`` — which Strands
calls per request — to mint fresh. A handful of lines that removes a class of
"worked in dev, expired in prod" failure.

Usage semantics are normalized here as they are on the Mantle path: OpenAI's
``input_tokens`` is inclusive of both cache buckets, which every cost path we
own treats as disjoint. See :mod:`apis.shared.models.usage_normalization`.
"""

import logging
import os
import re
from typing import Any, Dict, Optional

# The OpenAI Responses API's native param names are a property of the *API*,
# not of the transport, so this is the Mantle map aliased rather than copied —
# the two surfaces can never drift apart.
from apis.shared.observability.prompt_cache import (  # noqa: F401 - re-exported for this transport's callers
    EXPLICIT_CACHE_ENABLED_ENV,
    EXPLICIT_CACHE_REQUIRED_MODELS as _EXPLICIT_CACHE_REQUIRED_MODELS,
    explicit_prompt_cache_enabled,
    requires_explicit_cache as _requires_explicit_cache,
)

from .mantle import MANTLE_RESPONSES_PARAM_MAP as BEDROCK_RESPONSES_PARAM_MAP
from .usage_normalization import usage_normalized

logger = logging.getLogger(__name__)

__all__ = [
    "BEDROCK_RESPONSES_PARAM_MAP",
    "BEDROCK_RUNTIME_OPENAI_PATH",
    "EXPLICIT_CACHE_ENABLED_ENV",
    "EXPLICIT_CACHE_OPTIONS",
    "EXPLICIT_CACHE_TTL",
    "apply_explicit_prompt_cache",
    "move_system_prompt_to_developer_message",
    "sends_system_prompt_as_developer_message",
    "sanitizes_tool_schema_formats",
    "sanitize_request_tool_formats",
    "strip_unsupported_schema_formats",
    "build_bedrock_responses_model",
    "build_prompt_cache_key",
    "explicit_prompt_cache_enabled",
    "get_bedrock_runtime_openai_base_url",
]

# bedrock-runtime is a regional endpoint on amazonaws.com (Mantle is api.aws).
_BEDROCK_RUNTIME_HOST_TEMPLATE = "https://bedrock-runtime.{region}.amazonaws.com"

# The OpenAI-compatible base path. Unlike Mantle — where the path varies by
# model family and the SDK derives it from the model id — bedrock-runtime
# serves every OpenAI-compatible model from this one path.
BEDROCK_RUNTIME_OPENAI_PATH = "/openai/v1"

# Cross-Region inference profile prefixes. GPT-5.6 is not offered as an
# in-Region model on this endpoint, so a bare `openai.` id is a
# misconfiguration — but this is a warning, not a gate: a future model may
# well be served in-Region and should not need a code change to run.
_INFERENCE_PROFILE_PREFIXES = ("us.", "global.", "eu.", "apac.")


def get_bedrock_runtime_openai_base_url(region: Optional[str] = None) -> str:
    """OpenAI-compatible base URL for ``bedrock-runtime`` in ``region``.

    Args:
        region: AWS region. ``None`` -> ``AWS_REGION``.

    Returns:
        e.g. ``https://bedrock-runtime.us-west-2.amazonaws.com/openai/v1``.

    Raises:
        ValueError: When no region can be resolved. Deliberately loud: this
            endpoint is regional and silently defaulting to some other region
            produces an opaque auth failure at the first turn, not a clear one.
    """
    resolved = _resolve_region(region)
    return _BEDROCK_RUNTIME_HOST_TEMPLATE.format(region=resolved) + BEDROCK_RUNTIME_OPENAI_PATH


def _resolve_region(region: Optional[str]) -> str:
    """Resolve the region for both the base URL and the token signature."""
    resolved = region or os.environ.get("AWS_REGION")
    if not resolved:
        raise ValueError(
            "No AWS region available for the bedrock-runtime OpenAI endpoint. "
            "Set AWS_REGION, or pin a region on the managed model."
        )
    return resolved


def _warn_on_missing_inference_profile(model_id: str) -> None:
    """Log when a model id names no cross-Region inference profile."""
    if not model_id.startswith(_INFERENCE_PROFILE_PREFIXES):
        logger.warning(
            "Model id %r names no inference profile (expected one of %s). "
            "bedrock-runtime does not offer in-Region inference for the "
            "GPT-5.6 family, so this will likely be rejected — record the "
            "profile-prefixed id on the managed model.",
            model_id,
            ", ".join(_INFERENCE_PROFILE_PREFIXES),
        )


# ── Explicit prompt caching (GPT-5.6) ────────────────────────────────────────
#
# ⛔ OPT-IN, DEFAULT OFF — measured as a pessimization on our workload.
#
# The plan was: mark where the reusable prefix ends, so a change in
# conversation history costs a *read* of the static prefix rather than a full
# re-write at the 1.25x premium. That reasoning had the counterfactual wrong.
# GPT-5.6's default **implicit** caching does not re-write history when it
# grows — it appends the delta — so a single breakpoint after the static
# prefix does not save a re-write. It stops the history being cached at all.
#
# Measured live on `us.openai.gpt-5.6-sol` (dev-ai, us-west-2, 8k static
# prefix, 5 turns, ~1.5k tokens of history growth per turn), priced at the
# Price List ratios (input 1x, cache read 0.1x, cache write 1.25x):
#
#                uncached input   cacheRead   cacheWrite   input-equivalents
#   explicit            22,790      23,228        5,807              32,372
#   implicit                10      38,410       13,405              20,607
#
# Explicit cost ~57% MORE. Under explicit the uncached input grew every turn
# (1,516 -> 7,600) while cacheRead stayed flat at 5,807; under implicit the
# whole growing conversation stayed cached.
#
# The code is kept because the placement, not the mechanism, is what failed —
# the API allows up to 4 breakpoints, and a scheme that also marks the end of
# history could plausibly beat implicit. Nobody should turn this on again
# without re-running `scripts/probe_gpt56_cache_rates.py --mode both
# --grow-history` and beating the implicit arm.
#
# ⛔ THE SECOND-BREAKPOINT IDEA ABOVE WAS TESTED AND LOSES. Measured on Kimi
# K3 (2026-09-21, dev-ai, unique prefix per arm, 7.7k static prefix, 5 turns
# with a tool-result blob appended each turn, US CRIS rates):
#
#                              read    write  uncached   5-turn $
#   one breakpoint (ships)    30,740    7,685    11,610    0.08016
#   + end-of-history bp       30,740   19,155       140    0.08962   +11.8%
#
# The second breakpoint re-WRITES the whole growing history every turn
# (1,147 -> 2,294 -> 3,441 -> 4,588) and never reads it back — cache reads stay
# pinned at the static prefix in both arms. Marking a boundary whose content
# changes every turn just moves history from the $3.30 input rate to the $4.125
# write rate: 1.25x worse, by construction rather than by accident.
#
# Two mechanics worth knowing before anyone tries a variant:
#   - A breakpoint is REJECTED on an assistant `output_text` block —
#     "prompt_cache_breakpoint must be attached to a content block that renders
#     cacheable prompt content". It has to ride user/developer input content.
#   - Lookup did not do longest-prefix matching. Turn N+1's history contains
#     turn N's as a prefix, yet nothing from the earlier entry was read back.
#
# Not tested: a breakpoint PINNED at a fixed history offset for several turns
# (stable content, so it could actually be read). That is the only variant of
# this idea still open, and it caches a fixed early chunk while the tail keeps
# growing uncached — so the ceiling on it is small.
#
# Opt-in: only the literal string "true" enables it.
#
# ⚠️ Deliberately NOT wired into the CDK Runtime construct.
# `AWS::BedrockAgentCore::Runtime` caps EnvironmentVariables at 50 and
# `inference-agentcore-construct.ts` is AT that cap — a 51st entry fails
# CloudFormation *changeset validation*, i.e. after synth, tsc, jest and green
# CI (it broke the dev Platform Stack deploy on 2026-08-05).
#
# Defined in `apis.shared.observability.prompt_cache` (`EXPLICIT_CACHE_ENABLED_ENV`),
# beside the cache windows, so the cache classifier reads the same rule without
# importing this transport.

# ── …but the measurement above is about GPT-5.6, and it does not generalize ──
#
# Models on this transport that REQUIRE explicit mode to cache at all. For
# these the env flag above is irrelevant: without explicit controls they do not
# merely fail to save, they bill a full cache WRITE every turn and never read
# one back — strictly worse than not caching.
#
# Measured clean-room on 2026-09-21 (dev-ai, us-west-2, unique prefix per arm
# so no arm could read another's entry; 10.5k stable prefix, 4 turns, priced at
# US CRIS $3.30 / $0.33 / $4.125):
#
#                                        read    write  uncached     4-turn $
#   kimi-k3  stock (no options)             0   42,008        28      0.17338
#   kimi-k3  developer-message placement    0   42,024        28      0.17344
#   kimi-k3  options, no breakpoint    23,040        0    19,008      0.07033
#   kimi-k3  FULL explicit (opts+bp)  31,458   10,486       112      0.05401
#   gpt-5.6-luna  stock (control)     31,263   10,421         8      0.05333
#
# Three things that read backwards from the GPT-5.6 result:
#
#   1. Kimi K3's model card says it "supports implicit (automatic) prompt
#      caching" by default. On this endpoint that is a write every turn and a
#      read never. The same 4 turns UNCACHED would be 42,036 tok * $3.30 =
#      $0.1387 — so stock "caching" costs **25% MORE than no caching at all**,
#      for the life of every session.
#   2. `prompt_cache_options` is the deciding variable, not breakpoint
#      placement: moving the prefix into a developer message changed nothing
#      ($0.17344 vs $0.17338), while adding the options alone recovered most of
#      the saving.
#   3. Full explicit lands the model on the control's efficiency ($0.05401 vs
#      $0.05333) — a **69% saving against stock**, which is the opposite sign
#      to the 57% pessimization the env flag exists to prevent on GPT-5.6.
#
# So the decision has to be PER MODEL. This is a code-level tuple rather than a
# second env var on purpose: `AWS::BedrockAgentCore::Runtime` caps
# EnvironmentVariables at 50, `inference-agentcore-construct.ts` is AT that cap,
# and a 51st entry fails changeset validation after synth, tsc, jest and green
# CI — which is why the flag above was never wired into CDK either.
#
# ⛔ AND IT DOES NOT GENERALIZE TO KIMI K3.1 EITHER — the next model in the
# same family has the opposite sign again. Measured clean-room on 2026-11-15
# (dev-ai, us-west-2, unique prefix per arm, 6.7k stable prefix, 4 turns with
# history carried, priced at US CRIS $4.40 / $0.22 / $5.50):
#
#                                          read    write  uncached  4-turn in $
#   kimi-k3.1  stock (no options)        20,541        0     7,031      0.03546
#   kimi-k3.1  options, no breakpoint         0        0    27,466      0.12085
#   kimi-k3.1  FULL explicit (opts+bp)   20,223    6,741       512      0.04378
#
# K3.1's stock implicit caching works: it reports no write on turn 1 and reads
# the WHOLE growing conversation back on every later turn, where explicit
# pins reads at the static prefix and bills a write on top (+23% here, and the
# gap widens with history — through a Strands agent with a tool call each turn,
# stock input was ~40% cheaper). So K3.1 must stay OFF this list.
#
# Matched on the model id after the inference-profile prefix, not as a
# substring: `us.` / `global.` / `in.` all hit, but `moonshotai.kimi-k3.1`
# does NOT — a substring match on "moonshotai.kimi-k3" swept it onto the
# measurably worse path.
#
# Defined in `apis.shared.observability.prompt_cache` (`EXPLICIT_CACHE_REQUIRED_MODELS`).


# Request-level cache controls. `ttl` is the string form of the same window
# the cache-status classifier measures gaps against
# (``OPENAI_RESPONSES_CACHE_TTL_SECONDS``); a test asserts the two agree so a
# change to one cannot silently diverge from the other.
EXPLICIT_CACHE_TTL = "30m"
EXPLICIT_CACHE_OPTIONS: Dict[str, str] = {"mode": "explicit", "ttl": EXPLICIT_CACHE_TTL}

# Marks the end of the reusable prefix. Goes on a *content block*, not on the
# request — see the AWS explicit-prompt-caching guidance for GPT-5.6.
_CACHE_BREAKPOINT = {"mode": "explicit"}


# ── GPT-6.2 and 6.3: the system prompt caches only as a developer message ──
#
# Strands sends the system prompt as the top-level ``instructions`` string. The
# GPT-6.2 and 6.3 families never cache ``instructions``: they bill them as plain
# input on every call, while the conversation behind them does cache. Measured on dev
# 2026-12-01 (us-west-2, ``us.openai.gpt-6.2-sol``, unique 8k system prompt
# per arm, ~1.5k of history added a turn, 4 turns; turn 4 shown):
#
#                                         input   read   write   turn 4 $
#   stock (``instructions``)              5,813  4,556   1,521    0.0175
#   developer message, implicit               2 10,368   1,521    0.0053
#   explicit (developer + breakpoint)     6,079  5,811       0    0.0140
#
# Moved into a leading ``developer`` message with no cache options, the whole
# prefix caches the way it does on GPT-6.1 Sol; explicit mode caches the system
# prompt but leaves the growing history uncached. On the deployed turn path the
# uncached part was 2,754 tokens a turn, ~48% of a warm turn's cost.
#
# GPT-6.3 Astra behaves the same. Measured on dev 2026-12-13 (us-west-2,
# ``us.openai.gpt-6.3-astra``, unique 7,248-token system prompt, 3 calls per
# arm): as ``instructions``, 0 cached on every call; as a developer message,
# 7,246 cached from the second call on.
#
# Upstream does a similar move from its model info
# (``capabilities.systemPromptPlacement: "message"``: GPT-6.2 since 1.66.0,
# harness-sdk #6396; GPT-6.3 Astra since 1.70.0, #7054). It never runs here:
# ``BedrockRuntimeResponsesModel._format_request_system_prompt`` always returns
# ``instructions``, so this mover stays the only one. Upstream's message has no
# ``"type": "message"``, so switching movers would change the bytes of every
# live GPT-6.2/6.3 conversation (one cache re-write each), and the explicit-cache
# path needs ``instructions`` to place its breakpoint. Don't retire this for an
# upstream model-info entry; retire it only by measuring that upstream's bytes
# cache the same and accepting the one-time re-write. #7066 (open) would mark
# every ``gpt-6*`` id; our override makes that inert too.
#
# Matched as a family after any inference-profile prefix: ``gpt-6.2-sol``,
# ``gpt-6.2-astra`` and ``gpt-6.3-astra``, not ``gpt-6.21`` or ``gpt-6.31``.
# Adding a model? Its caching decision checklist is .kiro/steering/model-caching.md.
DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES = ("openai.gpt-6.2", "openai.gpt-6.3")


_DEVELOPER_MESSAGE_PATTERNS = tuple(
    re.compile(r"(?:^|\.)" + re.escape(family) + r"(?:-|$)") for family in DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES
)


def sends_system_prompt_as_developer_message(model_id: Optional[str]) -> bool:
    """Whether ``model_id`` gets its system prompt as a leading ``developer`` message."""
    mid = (model_id or "").strip().lower()
    return any(pattern.search(mid) for pattern in _DEVELOPER_MESSAGE_PATTERNS)


def move_system_prompt_to_developer_message(request: Dict[str, Any]) -> Dict[str, Any]:
    """Re-express ``instructions`` as a leading ``developer`` message, nothing more.

    No breakpoint and no cache options: the model's implicit caching then covers
    the system prompt and the history behind it. Mutates ``request`` in place and
    returns it; a request with no ``instructions`` is returned untouched.
    """
    instructions = request.get("instructions")
    if not instructions:
        return request
    developer_message = {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": instructions}],
    }
    request.pop("instructions", None)
    request["input"] = [developer_message, *(request.get("input") or [])]
    return request


# Kimi on bedrock-runtime rejects a request whose tool schema carries a string
# ``format`` it does not know anywhere below the root's own properties: the
# HTTP response is 200 and the stream then fails with "The task request was
# rejected by the target", before any token. Google's Gmail MCP server puts
# ``format: "byte"`` on ``Attachment.content`` (a ``$defs`` entry reached from
# ``create_draft``, ``update_draft``, ``send_message``, ``reply`` and
# ``forward``), so every turn of a user with Gmail connected failed.
#
# Measured on dev (us-west-2, 2026-12-14) against ``us.moonshotai.kimi-k3.1``,
# one nested string property per request: the formats below pass; ``byte``,
# ``binary``, ``int64`` on a string, ``idn-email``, ``idn-hostname``,
# ``uri-reference``, ``iri``, ``iri-reference``, ``uri-template``,
# ``json-pointer``, ``relative-json-pointer``, ``regex`` and a made-up value
# fail, as does an untyped node or an ``anyOf`` branch carrying one. The
# accepted set is OpenAI's strict-mode list plus ``uri``. Integer and number
# formats (``int32``, ``int64``, ``double``) pass. GPT-6.2 Sol, GPT-6.3 Astra
# and Ergo 1.0 accept every one of these, so only this family is rewritten.
#
# A ``format`` is an annotation the model reads as a hint; nothing validates
# arguments against it, so dropping one loses no behaviour. Matched as a family
# after any inference-profile prefix: ``kimi-k3`` and ``kimi-k3.1``, which both
# refuse (Chat Completions as well as Responses), not ``kimi-k2.5``, which
# accepts ``byte`` on Mantle.
TOOL_SCHEMA_FORMAT_SANITIZED_FAMILIES = ("moonshotai.kimi-k3",)

_TOOL_SCHEMA_FORMAT_PATTERNS = tuple(
    re.compile(r"(?:^|\.)" + re.escape(family) + r"(?:[.-]|$)") for family in TOOL_SCHEMA_FORMAT_SANITIZED_FAMILIES
)

_KEPT_STRING_FORMATS = frozenset(
    {"date-time", "date", "time", "duration", "email", "hostname", "ipv4", "ipv6", "uri", "uuid"}
)
_KEPT_NUMERIC_FORMATS = frozenset({"int32", "int64", "float", "double"})
_NUMERIC_TYPES = frozenset({"integer", "number"})

# Keywords whose values are data, not subschemas: a ``format`` key inside one
# is an example value, never an annotation, and must be left alone.
_SCHEMA_DATA_KEYWORDS = frozenset({"enum", "const", "default", "examples", "example"})


def sanitizes_tool_schema_formats(model_id: Optional[str]) -> bool:
    """Whether ``model_id``'s tool schemas lose the ``format`` values it refuses."""
    mid = (model_id or "").strip().lower()
    return any(pattern.search(mid) for pattern in _TOOL_SCHEMA_FORMAT_PATTERNS)


def _keeps_format(node: Dict[str, Any], value: str) -> bool:
    if value in _KEPT_STRING_FORMATS:
        return True
    types = node.get("type")
    type_set = {types} if isinstance(types, str) else set(types or ())
    return bool(type_set) and type_set <= _NUMERIC_TYPES and value in _KEPT_NUMERIC_FORMATS


def strip_unsupported_schema_formats(schema: Any) -> Any:
    """Return ``schema`` without the ``format`` values Kimi refuses.

    Copy-on-write: the input is never mutated (it is the registry's own tool
    spec, shared across turns), and a schema with nothing to drop comes back as
    the same object. Deterministic, so the converted ``toolConfig`` is
    byte-stable between turns.
    """
    if isinstance(schema, list):
        items = [strip_unsupported_schema_formats(item) for item in schema]
        return schema if all(new is old for new, old in zip(items, schema)) else items
    if not isinstance(schema, dict):
        return schema

    changed = False
    result: Dict[str, Any] = {}
    for key, value in schema.items():
        if key == "format" and isinstance(value, str) and not _keeps_format(schema, value):
            changed = True
            continue
        if key in _SCHEMA_DATA_KEYWORDS:
            result[key] = value
            continue
        new_value = strip_unsupported_schema_formats(value)
        changed = changed or new_value is not value
        result[key] = new_value
    return result if changed else schema


def _sanitized_tool(tool: Any) -> Any:
    """One function tool without refused formats, in either OpenAI wire shape.

    Responses puts ``parameters`` on the tool; Chat Completions nests it under
    ``function``. Anything else (a built-in such as ``web_search``) is returned
    as is.
    """
    if not isinstance(tool, dict) or tool.get("type") != "function":
        return tool
    if isinstance(tool.get("parameters"), dict):
        parameters = strip_unsupported_schema_formats(tool["parameters"])
        return tool if parameters is tool["parameters"] else {**tool, "parameters": parameters}
    function = tool.get("function")
    if isinstance(function, dict) and isinstance(function.get("parameters"), dict):
        parameters = strip_unsupported_schema_formats(function["parameters"])
        if parameters is not function["parameters"]:
            return {**tool, "function": {**function, "parameters": parameters}}
    return tool


def sanitize_request_tool_formats(request: Dict[str, Any]) -> Dict[str, Any]:
    """Strip refused ``format`` values from every function tool in ``request``.

    Takes a Responses or a Chat Completions body. Replaces ``request["tools"]``
    with a new list (the formatter's list may alias configured built-in tools,
    and a gateway body is the client's own) and only the tools that changed.
    """
    tools = request.get("tools")
    if not isinstance(tools, list) or not tools:
        return request
    request["tools"] = [_sanitized_tool(tool) for tool in tools]
    return request


def build_prompt_cache_key(
    system_prompt: Optional[str],
    tool_specs: Optional[Any],
) -> str:
    """Cache key for requests that share a prefix.

    Derived from the same fingerprints the prompt-cache observability layer
    records on each call, so requests with an identical static prefix route to
    one cache entry and any config change rotates the key *by construction* —
    there is no separate list to keep in sync.

    Deliberately covers only the static prefix (system prompt + tool
    definitions). Including conversation history would rotate the key every
    turn, which is precisely the cache-busting this exists to prevent.
    """
    from apis.shared.models.tool_specs import model_facing_tool_specs
    from apis.shared.observability import fingerprint_canonical_json, fingerprint_text

    # Only what the Responses formatter sends: an MCP tool's `outputSchema`
    # must not move the key, or a GitHub schema edit routes to a cold cache.
    return f"{fingerprint_text(system_prompt)}:{fingerprint_canonical_json(model_facing_tool_specs(tool_specs))}"


def apply_explicit_prompt_cache(
    request: Dict[str, Any],
    system_prompt: Optional[str],
    tool_specs: Optional[Any],
) -> Dict[str, Any]:
    """Stamp explicit cache controls onto a formatted Responses request.

    Strands emits the system prompt as the top-level ``instructions`` string,
    but a breakpoint has to sit on a *content block*. So the instructions are
    re-expressed as the ``developer`` message the AWS guidance shows, placed at
    the head of ``input`` and carrying the breakpoint — which puts the cache
    boundary exactly at the end of the static prefix (tools + system), before
    any conversation history.

    Args:
        request: The request dict from ``OpenAIResponsesModel._format_request``.
            Mutated in place and returned.
        system_prompt: This turn's system prompt.
        tool_specs: This turn's tool specifications.

    Returns:
        ``request``.

    Note:
        With no system prompt there is no content block marking the end of a
        static prefix, so this returns the request untouched and the model
        keeps its default **implicit** caching. Switching to explicit mode with
        a badly placed boundary would be worse than not switching at all.
    """
    instructions = request.get("instructions")
    if not instructions:
        return request

    developer_message = {
        "type": "message",
        "role": "developer",
        "content": [
            {
                "type": "input_text",
                "text": instructions,
                "prompt_cache_breakpoint": dict(_CACHE_BREAKPOINT),
            }
        ],
    }
    request.pop("instructions", None)
    existing_input = request.get("input")
    request["input"] = [developer_message, *(existing_input or [])]

    # `prompt_cache_key` is a first-class SDK parameter; `prompt_cache_options`
    # is not, so it rides `extra_body`. Merge rather than assign — a caller's
    # `params` may already carry an extra_body.
    request.setdefault("prompt_cache_key", build_prompt_cache_key(system_prompt, tool_specs))
    extra_body = dict(request.get("extra_body") or {})
    extra_body.setdefault("prompt_cache_options", dict(EXPLICIT_CACHE_OPTIONS))
    request["extra_body"] = extra_body

    return request


_model_cls: Optional[type] = None


def _bedrock_responses_model_cls() -> type:
    """Build (once) the model class used for this transport.

    Two layers over Strands' ``OpenAIResponsesModel``:

    1. a per-request bearer-token mint, because ``client_args`` is resolved
       once at construction and our token is short-term;
    2. the OpenAI usage normalization every OpenAI-family model needs.

    Memoized so repeated agent builds reuse one type — keeps ``isinstance``
    stable and avoids leaking a class per turn.
    """
    global _model_cls
    if _model_cls is not None:
        return _model_cls

    # Lazy import: strands is heavy, and apis.shared is imported broadly.
    from strands.models import OpenAIResponsesModel

    class BedrockRuntimeResponsesModel(OpenAIResponsesModel):
        """``OpenAIResponsesModel`` that re-mints its Bedrock bearer token per request."""

        def __init__(self, bedrock_region: str, **kwargs: Any) -> None:
            # Set before super().__init__ so a base-class call into
            # _resolve_client_args() during construction still resolves.
            self._bedrock_region = bedrock_region
            # Captured here rather than read back off the SDK's config so the
            # per-model cache gate cannot break on an SDK config-shape change.
            self._bedrock_model_id = str(kwargs.get("model_id") or "")
            super().__init__(**kwargs)

        def _resolve_client_args(self) -> Dict[str, Any]:
            """Return client kwargs with a freshly minted bearer token.

            Strands calls this per request. The token is a presigned SigV4
            request that expires with the signing credentials (12h cap), so
            minting here rather than at construction is what keeps a
            long-lived model instance working.
            """
            # Lazy import keeps boto3 off this module's import path.
            from apis.shared.bedrock.bearer_token import generate_bedrock_bearer_token

            args = dict(super()._resolve_client_args())
            args["api_key"] = generate_bedrock_bearer_token(self._bedrock_region)
            return args

        def _format_request_system_prompt(self, system_prompt: str, request: Dict[str, Any]) -> Dict[str, Any]:
            """Always ``instructions``; :meth:`_format_request` decides where it goes.

            strands-agents 1.66.0 (#6396) moves the system prompt into a leading
            ``developer`` message itself for the ids its model info marks
            ``systemPromptPlacement: message`` (GPT-6.2), as
            ``{"role": "developer", ...}`` with no ``"type"``. We already move it
            for the same ids, as the measured ``{"type": "message", ...}``, and the
            opt-in explicit-cache path reads ``instructions`` to place its
            breakpoint. Two movers would change the bytes of every live GPT-6.2
            conversation and leave the explicit path nothing to mark, so ours
            stays the only one.
            """
            return {"instructions": system_prompt}

        def _format_request(
            self,
            messages: Any,
            tool_specs: Optional[Any] = None,
            system_prompt: Optional[str] = None,
            *args: Any,
            **kwargs: Any,
        ) -> Dict[str, Any]:
            """Format the request, then mark where the reusable prefix ends.

            The three leading parameters are named because this override needs
            two of them; ``tool_choice`` / ``model_state`` (and anything a
            future SDK adds) ride ``*args`` / ``**kwargs`` untouched. Strands
            calls this both positionally with five arguments and by keyword,
            so both forms have to work.
            """
            request = super()._format_request(messages, tool_specs, system_prompt, *args, **kwargs)
            if sanitizes_tool_schema_formats(self._bedrock_model_id):
                sanitize_request_tool_formats(request)
            if explicit_prompt_cache_enabled(self._bedrock_model_id):
                return apply_explicit_prompt_cache(
                    request, system_prompt=system_prompt, tool_specs=tool_specs
                )
            if sends_system_prompt_as_developer_message(self._bedrock_model_id):
                return move_system_prompt_to_developer_message(request)
            return request

    _model_cls = usage_normalized(BedrockRuntimeResponsesModel)
    return _model_cls


def build_bedrock_responses_model(
    model_id: str,
    region: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
):
    """Build a Strands Responses model targeting ``bedrock-runtime``.

    Args:
        model_id: A cross-Region inference profile id, e.g.
            ``us.openai.gpt-5.6-sol`` or ``global.openai.gpt-5.6-sol``.
        region: AWS region for the endpoint and the token signature. ``None``
            -> ``AWS_REGION``. One resolved value drives both, so the URL and
            the signature can never disagree.
        params: Already-native Responses params (canonical names must be
            pre-translated via :data:`BEDROCK_RESPONSES_PARAM_MAP`). Spread
            verbatim into ``responses.create()`` by the SDK.

    Returns:
        A configured Responses model reporting disjoint token usage.

    Raises:
        ValueError: When no region can be resolved.
    """
    resolved_region = _resolve_region(region)
    _warn_on_missing_inference_profile(model_id)

    # base_url is fixed for the life of the model; only api_key is re-minted
    # per request (see BedrockRuntimeResponsesModel._resolve_client_args).
    # A placeholder api_key is supplied because the OpenAI client requires one
    # at construction; it is replaced before any request goes out.
    client_args: Dict[str, Any] = {
        "base_url": _BEDROCK_RUNTIME_HOST_TEMPLATE.format(region=resolved_region)
        + BEDROCK_RUNTIME_OPENAI_PATH,
        "api_key": "placeholder-replaced-per-request",
    }

    config: Dict[str, Any] = {"model_id": model_id}
    if params:
        config["params"] = params

    return _bedrock_responses_model_cls()(
        bedrock_region=resolved_region,
        client_args=client_args,
        **config,
    )
