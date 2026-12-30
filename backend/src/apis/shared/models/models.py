"""Managed model data models.

These models define the structure for managed models used across
app API and inference API deployments.
"""

from pydantic import BaseModel, Field, ConfigDict, computed_field, field_validator, model_validator
from typing import Any, Dict, List, Optional
from datetime import datetime
from enum import Enum

from apis.shared.models.data_handling import (
    NOTICE_MAX_LENGTH,
    DataHandling,
    effective_notice,
    notice_digest,
)
from apis.shared.models.model_icons import model_icon_url, normalize_icon_slug


class ModelParamSpec(BaseModel):
    """Capability + bounds for a single inference parameter on a model.

    Stored per-model in the registry. Drives both the admin form (what's
    tweakable, what bounds to enforce) and the runtime gate (whether to
    pass the param through to the provider SDK at all).
    """
    model_config = ConfigDict(populate_by_name=True)

    supported: bool = True
    min: Optional[float] = None
    max: Optional[float] = None
    allowed: Optional[list[Any]] = Field(
        None,
        description="Permissible values for enum-style params (e.g. `effort`: "
                    "low/medium/high/xhigh/max). When set, `default` and any "
                    "user override must be a member; `min`/`max` don't apply. "
                    "Keep ordered low->high so future clamping (request `max`, "
                    "model caps at `high`) can degrade gracefully."
    )
    default: Optional[Any] = Field(
        None,
        description="Value sent when the user doesn't override. Type depends on the param "
                    "(number for temperature/top_p, int budget for thinking, "
                    "string for effort, etc.)."
    )
    locked: bool = Field(
        False,
        description="If true, the admin default is final and user overrides are ignored. "
                    "Used by Phase 2 user-tweak surface; ignored today."
    )

    @model_validator(mode="after")
    def _check_bounds(self) -> "ModelParamSpec":
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must be <= max")
        if isinstance(self.default, (int, float)):
            if self.min is not None and self.default < self.min:
                raise ValueError("default must be >= min")
            if self.max is not None and self.default > self.max:
                raise ValueError("default must be <= max")
        if self.allowed is not None:
            if not self.allowed:
                raise ValueError("allowed must be non-empty when set")
            if self.default is not None and self.default not in self.allowed:
                raise ValueError("default must be one of allowed")
        return self


class SupportedParams(BaseModel):
    """Per-model inference parameter capability map.

    Open-ended dict keyed by canonical param name (`temperature`, `top_p`,
    `top_k`, `max_tokens`, `thinking`, `reasoning_effort`, ...). Each
    provider's `ModelConfig.to_<provider>_config()` translates canonical
    names into the SDK-specific shape and silently drops unknown keys.

    For ``thinking``, ``ModelParamSpec.default`` carries the budget in
    tokens (int >= 1024, or 0/None to disable). The provider translator
    wraps a truthy value into the Anthropic ``{type: "enabled",
    budget_tokens: N}`` shape on older models, or ``{type: "adaptive"}``
    on models that require adaptive thinking (Opus 4.6/4.7, Sonnet 4.6) —
    where the int just means "thinking on" and depth is governed by the
    separate ``effort`` param.
    """
    model_config = ConfigDict(populate_by_name=True)

    params: Dict[str, ModelParamSpec] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_thinking_invariants(self) -> "SupportedParams":
        """Enforce Anthropic's extended-thinking rules at config time.

        Catches the two failure modes that would otherwise only surface as a
        Bedrock 400 mid-conversation: budget below the 1024 floor, or budget
        >= max_tokens. Skipped when thinking is unsupported or disabled.
        """
        thinking = self.params.get("thinking")
        if thinking is None or not thinking.supported:
            return self
        budget = thinking.default
        if budget in (None, False, 0):
            return self
        # bool is a subclass of int — reject it explicitly so a stale `true`
        # default from the old toggle schema fails loudly instead of being
        # interpreted as a 1-token budget. Whole-number floats are accepted
        # and coerced because DynamoDB roundtrips numeric fields through
        # Decimal → float, so an int stored from the admin form comes back
        # as `4096.0` and would otherwise fail this check on every list call.
        if isinstance(budget, bool):
            raise ValueError("thinking default must be an int budget (>= 1024) or null/0")
        if isinstance(budget, float):
            if not budget.is_integer():
                raise ValueError("thinking default must be an int budget (>= 1024) or null/0")
            budget = int(budget)
            thinking.default = budget
        elif not isinstance(budget, int):
            raise ValueError("thinking default must be an int budget (>= 1024) or null/0")
        if budget < 1024:
            raise ValueError("thinking budget must be >= 1024")
        max_tokens = self.params.get("max_tokens")
        mt_default = max_tokens.default if max_tokens else None
        if isinstance(mt_default, float) and mt_default.is_integer():
            mt_default = int(mt_default)
        if isinstance(mt_default, int) and not isinstance(mt_default, bool) and budget >= mt_default:
            raise ValueError("thinking budget must be < max_tokens default")
        return self


def _max_tokens_within_ceiling(
    max_output_tokens: Optional[int],
    supported_params: Optional[SupportedParams],
) -> None:
    """Reject a max_tokens spec that lets the runtime request more output
    than the model can physically produce.

    Mirrors the Angular ``maxTokensCeilingValidator``. Only checks when both
    the model ceiling and a *supported* max_tokens spec are present in the
    same payload — a partial update touching only one side is left to the
    per-field bounds rules.
    """
    if max_output_tokens is None or supported_params is None:
        return
    spec = supported_params.params.get("max_tokens")
    if spec is None or not spec.supported:
        return
    if spec.max is not None and spec.max > max_output_tokens:
        raise ValueError("max_tokens max must be <= maxOutputTokens")
    if (
        isinstance(spec.default, (int, float))
        and not isinstance(spec.default, bool)
        and spec.default > max_output_tokens
    ):
        raise ValueError("max_tokens default must be <= maxOutputTokens")


class ModelStatus(str, Enum):
    """Lifecycle of a managed model — docs/specs/model-retirement.md §7.

    Deliberately separate from ``enabled``. ``enabled`` is an on/off switch that
    already means other things (a voice-only row is off in chat), and flipping it
    403s every Designer save of an Agent that keeps the model (§3). ``status``
    is read by the pickers (``deprecated``: no *new* selection) and by the
    runtime (``retired``: redirect to ``replacedBy``, or deny when there is none).
    """

    ACTIVE = "active"
    DEPRECATED = "deprecated"
    RETIRED = "retired"


RETIREMENT_NOTE_MAX_LENGTH = 300


def _blank_to_none(value: object) -> object:
    """An empty or whitespace-only string is "unset" — the admin form posts ``""``
    for an untouched optional input, and a stored ``""`` would render an empty
    reason line rather than none at all."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _check_retires_on(value: Optional[str]) -> Optional[str]:
    """Reject anything that is not a plain ISO date.

    Stored as a string because it is displayed, never computed with — which is
    exactly why it is guarded on the way in: "soon" or "9/30/26" would otherwise
    persist and reach the SPA as-is. ``""`` passes: it is the update path's
    "clear it" sentinel.
    """
    if not value:
        return value
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"retiresOn must be an ISO date (YYYY-MM-DD), got '{value}'")
    return value


class ManagedModelCreate(BaseModel):
    """Request model for creating a managed model."""
    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(..., alias="modelId", min_length=1)
    model_name: str = Field(..., alias="modelName", min_length=1)
    short_description: Optional[str] = Field(
        None,
        alias="shortDescription",
        max_length=80,
        description="One-line reason a user would pick this model, shown under its name "
                    "in the chat model picker. Keep it short — the picker truncates.",
    )
    icon_slug: Optional[str] = Field(
        None,
        alias="iconSlug",
        description="Built-in vendor logo to show beside this model in the chat "
                    "picker (e.g. 'anthropic'). A crisp, theme-aware SVG the SPA "
                    "already ships — prefer it over an upload when we have one. "
                    "Send '' to clear it; an uploaded icon takes precedence.",
    )

    @field_validator("icon_slug")
    @classmethod
    def _validate_icon_slug(cls, value: Optional[str]) -> Optional[str]:
        # Normalizes case/whitespace and rejects a slug we ship no asset for,
        # which would otherwise render an invisible tile for every user.
        return normalize_icon_slug(value)

    provider: str = Field(..., min_length=1)
    provider_name: str = Field(..., alias="providerName", min_length=1)
    input_modalities: List[str] = Field(..., alias="inputModalities", min_length=1)
    output_modalities: List[str] = Field(..., alias="outputModalities", min_length=1)
    max_input_tokens: int = Field(..., alias="maxInputTokens", ge=1)
    # Optional: newer reasoning/Responses-API models don't publish a discrete
    # output cap (output shares the context budget with reasoning tokens). This
    # value is only a ceiling for the admin-configured max_tokens inference
    # param — it is never sent to the provider — so leaving it unset is safe.
    max_output_tokens: Optional[int] = Field(None, alias="maxOutputTokens", ge=1)
    # Access control. Not stored on the model item: the admin routes write this
    # through to each named role's ``grantedModels``, which is the source of truth.
    allowed_app_roles: List[str] = Field(
        default_factory=list,
        alias="allowedAppRoles",
        description="AppRole IDs that should grant this model. Written through to each "
                    "role's grantedModels; not persisted on the model record."
    )
    available_to_roles: List[str] = Field(
        default_factory=list,
        alias="availableToRoles",
        description="[DEPRECATED] Legacy JWT role names. Use allowedAppRoles instead. "
                    "During transition, access is granted if user matches EITHER field."
    )
    enabled: bool = True
    input_price_per_million_tokens: float = Field(..., alias="inputPricePerMillionTokens", ge=0)
    output_price_per_million_tokens: float = Field(..., alias="outputPricePerMillionTokens", ge=0)
    cache_write_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheWritePricePerMillionTokens",
        ge=0,
        description="Price per million tokens written to cache (Bedrock only, ~25% markup)"
    )
    cache_read_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheReadPricePerMillionTokens",
        ge=0,
        description="Price per million tokens read from cache (Bedrock only, ~90% discount)"
    )
    # Speech-to-speech models (Nova 2 Sonic) bill speech tokens on their own
    # rate card, an order of magnitude above their text rates. `input`/`output`
    # above are the TEXT rates for such a model; these two carry the speech
    # rates. Absent on every text model.
    speech_input_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechInputPricePerMillionTokens",
        ge=0,
        description="Price per million SPEECH input tokens (speech-to-speech models only)"
    )
    speech_output_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechOutputPricePerMillionTokens",
        ge=0,
        description="Price per million SPEECH output tokens (speech-to-speech models only)"
    )
    # Long-context pricing. Some models bill a prompt over a token threshold on
    # a second rate card: Claude Haiku 5.5 at 5x on every bucket above 100,000,
    # the OpenAI family at 2x input / cache and 1.5x output above 272,000. The
    # threshold counts input + cache read + cache write; the multipliers apply
    # to the whole call. `CostCalculator.rates_for_call` is the one reader.
    # Absent on a model with one rate card.
    long_context_threshold_tokens: Optional[int] = Field(
        None,
        alias="longContextThresholdTokens",
        ge=1,
        description="Prompt tokens (input + cache read + cache write) above which the long-context rates apply"
    )
    long_context_input_multiplier: Optional[float] = Field(
        None,
        alias="longContextInputMultiplier",
        ge=1,
        description="Multiplier on the input, cache-read and cache-write rates above the threshold"
    )
    long_context_output_multiplier: Optional[float] = Field(
        None,
        alias="longContextOutputMultiplier",
        ge=1,
        description="Multiplier on the output rate above the threshold"
    )
    long_context_max_input_tokens: Optional[int] = Field(
        None,
        alias="longContextMaxInputTokens",
        ge=0,
        description="The window a conversation opted in to long context compacts to; above the threshold and maxInputTokens. 0 is unset"
    )
    knowledge_cutoff_date: Optional[str] = Field(None, alias="knowledgeCutoffDate")
    supports_caching: Optional[bool] = Field(
        None,
        alias="supportsCaching",
        description="Whether this model supports prompt caching. Defaults to True for Bedrock Claude models, False for others."
    )
    is_default: bool = Field(
        False,
        alias="isDefault",
        description="Whether this is the default model for new sessions. Only one model can be default."
    )
    is_featured: bool = Field(
        True,
        alias="isFeatured",
        description="Whether the model appears at the top level of the chat model "
                    "picker. False collapses it into the picker's 'More models' "
                    "submenu. Defaults to True so an uncurated catalog keeps showing "
                    "every model where it always has."
    )
    mantle_api_mode: Optional[str] = Field(
        None,
        alias="apiMode",
        description="OpenAI-compatible API surface: 'chat' (OpenAI Chat "
                    "Completions, the default) or 'responses' (OpenAI Responses "
                    "API — required by models that don't serve Chat Completions, "
                    "e.g. openai.gpt-5.x). Selectable for provider='mantle'; "
                    "forced to 'responses' for provider='bedrock-responses', "
                    "which exists because GPT-5.6 caches only over that API. "
                    "Ignored for other providers."
    )
    mantle_region: Optional[str] = Field(
        None,
        alias="region",
        description="Region override for an OpenAI-compatible Bedrock surface "
                    "(provider='mantle' or 'bedrock-responses'): pins inference to "
                    "the region hosting the model (e.g. 'us-east-1'), independent "
                    "of where the app runs, and signs the bearer token for it. "
                    "Empty -> the app's region. Ignored for other providers."
    )
    mantle_endpoint_path: Optional[str] = Field(
        None,
        alias="mantleEndpointPath",
        description="[DEPRECATED] Bedrock Mantle endpoint path segment. The base "
                    "path is now derived by the SDK from the model id; accepted for "
                    "backward compatibility but ignored."
    )
    supported_params: Optional[SupportedParams] = Field(
        None,
        alias="supportedParams",
        description="Per-model inference parameter capabilities (temperature, top_p, etc.). "
                    "When None, the runtime sends no inference params."
    )

    status: ModelStatus = Field(
        ModelStatus.ACTIVE,
        description="Lifecycle: 'active', 'deprecated' (pickers refuse new selections) or "
                    "'retired' (the runtime invokes replacedBy instead, or denies the turn "
                    "when there is none). See docs/specs/model-retirement.md.",
    )
    replaced_by: Optional[str] = Field(
        None,
        alias="replacedBy",
        description="modelId of the successor. A retired model with one is redirected to "
                    "it on every runtime path; must name an existing, active model.",
    )
    retires_on: Optional[str] = Field(
        None,
        alias="retiresOn",
        description="ISO date (YYYY-MM-DD) of the cutover (Stage 3). Display only.",
    )
    retirement_note: Optional[str] = Field(
        None,
        alias="retirementNote",
        max_length=RETIREMENT_NOTE_MAX_LENGTH,
        description="Free text shown wherever a non-active model is surfaced. Display only.",
    )

    # Data handling (apis/shared/models/data_handling.py). A covered model's id
    # forces `provider_review` whatever is sent here.
    data_handling: Optional[DataHandling] = Field(
        None,
        alias="dataHandling",
        description="'standard', or 'provider_review' for a model whose provider keeps "
                    "conversations for review. Users confirm a notice before choosing one.",
    )
    data_handling_notice: Optional[str] = Field(
        None,
        alias="dataHandlingNotice",
        max_length=NOTICE_MAX_LENGTH,
        description="The notice for a provider_review model. Empty uses the platform's default.",
    )
    acknowledge_data_handling: Optional[bool] = Field(
        None,
        alias="acknowledgeDataHandling",
        description="The admin has read the data-handling notice. Required to create a "
                    "provider_review model enabled. Not stored.",
    )

    @field_validator("replaced_by", "retires_on", "retirement_note", "data_handling_notice", mode="before")
    @classmethod
    def _blank_lifecycle_to_none(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("retires_on")
    @classmethod
    def _validate_retires_on(cls, value: Optional[str]) -> Optional[str]:
        return _check_retires_on(value)

    @model_validator(mode="after")
    def _check_max_tokens_within_ceiling(self) -> "ManagedModelCreate":
        _max_tokens_within_ceiling(self.max_output_tokens, self.supported_params)
        return self


class ManagedModelUpdate(BaseModel):
    """Request model for updating a managed model."""
    model_config = ConfigDict(populate_by_name=True)

    model_id: Optional[str] = Field(None, alias="modelId", min_length=1)
    model_name: Optional[str] = Field(None, alias="modelName")
    short_description: Optional[str] = Field(
        None,
        alias="shortDescription",
        max_length=80,
        description="One-line reason a user would pick this model, shown under its name "
                    "in the chat model picker. Keep it short — the picker truncates.",
    )
    icon_slug: Optional[str] = Field(
        None,
        alias="iconSlug",
        description="Built-in vendor logo to show beside this model in the chat "
                    "picker (e.g. 'anthropic'). A crisp, theme-aware SVG the SPA "
                    "already ships — prefer it over an upload when we have one. "
                    "Send '' to clear it; an uploaded icon takes precedence.",
    )

    @field_validator("icon_slug")
    @classmethod
    def _validate_icon_slug(cls, value: Optional[str]) -> Optional[str]:
        # Same validation as create, except '' survives as '': on a PATCH it is
        # the only way to say "remove the slug", since None means "don't touch".
        return normalize_icon_slug(value, keep_clear_sentinel=True)

    provider: Optional[str] = None
    provider_name: Optional[str] = Field(None, alias="providerName")
    input_modalities: Optional[List[str]] = Field(None, alias="inputModalities")
    output_modalities: Optional[List[str]] = Field(None, alias="outputModalities")
    max_input_tokens: Optional[int] = Field(None, alias="maxInputTokens", ge=1)
    max_output_tokens: Optional[int] = Field(None, alias="maxOutputTokens", ge=1)
    # Access control. Not stored on the model item: the admin routes write this
    # through to each named role's ``grantedModels``, which is the source of truth.
    # None means "leave role grants alone"; [] means "revoke every direct grant".
    allowed_app_roles: Optional[List[str]] = Field(
        None,
        alias="allowedAppRoles",
        description="AppRole IDs that should grant this model. Written through to each "
                    "role's grantedModels; not persisted on the model record."
    )
    available_to_roles: Optional[List[str]] = Field(
        None,
        alias="availableToRoles",
        description="[DEPRECATED] Legacy JWT role names. Use allowedAppRoles instead."
    )
    enabled: Optional[bool] = None
    input_price_per_million_tokens: Optional[float] = Field(None, alias="inputPricePerMillionTokens", ge=0)
    output_price_per_million_tokens: Optional[float] = Field(None, alias="outputPricePerMillionTokens", ge=0)
    cache_write_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheWritePricePerMillionTokens",
        ge=0,
        description="Price per million tokens written to cache (Bedrock only, ~25% markup)"
    )
    cache_read_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheReadPricePerMillionTokens",
        ge=0,
        description="Price per million tokens read from cache (Bedrock only, ~90% discount)"
    )
    # Speech-to-speech models (Nova 2 Sonic) bill speech tokens on their own
    # rate card, an order of magnitude above their text rates. `input`/`output`
    # above are the TEXT rates for such a model; these two carry the speech
    # rates. Absent on every text model.
    speech_input_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechInputPricePerMillionTokens",
        ge=0,
        description="Price per million SPEECH input tokens (speech-to-speech models only)"
    )
    speech_output_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechOutputPricePerMillionTokens",
        ge=0,
        description="Price per million SPEECH output tokens (speech-to-speech models only)"
    )
    # Long-context pricing. Some models bill a prompt over a token threshold on
    # a second rate card: Claude Haiku 5.5 at 5x on every bucket above 100,000,
    # the OpenAI family at 2x input / cache and 1.5x output above 272,000. The
    # threshold counts input + cache read + cache write; the multipliers apply
    # to the whole call. `CostCalculator.rates_for_call` is the one reader.
    # Absent on a model with one rate card.
    long_context_threshold_tokens: Optional[int] = Field(
        None,
        alias="longContextThresholdTokens",
        ge=1,
        description="Prompt tokens (input + cache read + cache write) above which the long-context rates apply"
    )
    long_context_input_multiplier: Optional[float] = Field(
        None,
        alias="longContextInputMultiplier",
        ge=1,
        description="Multiplier on the input, cache-read and cache-write rates above the threshold"
    )
    long_context_output_multiplier: Optional[float] = Field(
        None,
        alias="longContextOutputMultiplier",
        ge=1,
        description="Multiplier on the output rate above the threshold"
    )
    long_context_max_input_tokens: Optional[int] = Field(
        None,
        alias="longContextMaxInputTokens",
        ge=0,
        description="The window a conversation opted in to long context compacts to; above the threshold and maxInputTokens. 0 removes it"
    )
    knowledge_cutoff_date: Optional[str] = Field(None, alias="knowledgeCutoffDate")
    supports_caching: Optional[bool] = Field(
        None,
        alias="supportsCaching",
        description="Whether this model supports prompt caching."
    )
    is_default: Optional[bool] = Field(
        None,
        alias="isDefault",
        description="Whether this is the default model for new sessions."
    )
    is_featured: Optional[bool] = Field(
        None,
        alias="isFeatured",
        description="Whether the model appears at the top level of the chat model "
                    "picker. False collapses it into the picker's 'More models' "
                    "submenu. Defaults to True so an uncurated catalog keeps showing "
                    "every model where it always has."
    )
    mantle_api_mode: Optional[str] = Field(
        None,
        alias="apiMode",
        description="OpenAI-compatible API surface: 'chat' or 'responses'. "
                    "Selectable for provider='mantle'; forced to 'responses' for "
                    "provider='bedrock-responses'. Ignored for other providers."
    )
    mantle_region: Optional[str] = Field(
        None,
        alias="region",
        description="Region override for an OpenAI-compatible Bedrock surface "
                    "(provider='mantle' or 'bedrock-responses'). Empty -> the "
                    "app's region. Ignored for other providers."
    )
    mantle_endpoint_path: Optional[str] = Field(
        None,
        alias="mantleEndpointPath",
        description="[DEPRECATED] Bedrock Mantle endpoint path segment; accepted "
                    "for backward compatibility but ignored (SDK derives the path)."
    )
    supported_params: Optional[SupportedParams] = Field(
        None,
        alias="supportedParams",
        description="Per-model inference parameter capabilities."
    )

    # Lifecycle. Same partial-update contract as iconSlug: None (absent) leaves
    # the stored value alone, and '' clears it — the only way to say "remove",
    # because the update dump drops None.
    status: Optional[ModelStatus] = None
    replaced_by: Optional[str] = Field(None, alias="replacedBy")
    retires_on: Optional[str] = Field(None, alias="retiresOn")
    retirement_note: Optional[str] = Field(
        None, alias="retirementNote", max_length=RETIREMENT_NOTE_MAX_LENGTH
    )

    # Data handling: same partial-update contract; '' on the notice clears it
    # back to the platform default.
    data_handling: Optional[DataHandling] = Field(None, alias="dataHandling")
    data_handling_notice: Optional[str] = Field(
        None, alias="dataHandlingNotice", max_length=NOTICE_MAX_LENGTH
    )
    # None, not False: an untouched field must drop out of the PATCH dump.
    acknowledge_data_handling: Optional[bool] = Field(
        None,
        alias="acknowledgeDataHandling",
        description="Required when the update enables a provider_review model, or marks "
                    "an enabled one. Not stored.",
    )

    @field_validator("replaced_by", "retires_on", "retirement_note", "data_handling_notice", mode="before")
    @classmethod
    def _strip_lifecycle(cls, value: object) -> object:
        # Whitespace-only collapses to '' (clear), never to None (leave alone).
        return value.strip() if isinstance(value, str) else value

    @field_validator("retires_on")
    @classmethod
    def _validate_retires_on(cls, value: Optional[str]) -> Optional[str]:
        return _check_retires_on(value)

    @model_validator(mode="after")
    def _check_max_tokens_within_ceiling(self) -> "ManagedModelUpdate":
        _max_tokens_within_ceiling(self.max_output_tokens, self.supported_params)
        return self


class ManagedModel(BaseModel):
    """Managed model with full details including cache pricing."""
    model_config = ConfigDict(populate_by_name=True)

    id: str
    model_id: str = Field(..., alias="modelId")
    model_name: str = Field(..., alias="modelName")
    short_description: Optional[str] = Field(
        None,
        alias="shortDescription",
        # Deliberately NOT length-capped here, unlike the create/update models.
        # This is the READ model: a stored value longer than the write-path cap
        # (hand-edited record, or a future cap that shrinks) would fail
        # validation and take the whole /models listing down with it. Bound the
        # input, be permissive about what is already persisted; the picker
        # truncates visually anyway.
        description="One-line reason a user would pick this model, shown under its name "
                    "in the chat model picker.",
    )
    icon_slug: Optional[str] = Field(
        None,
        alias="iconSlug",
        description="Built-in vendor logo slug (e.g. 'anthropic'). The SPA resolves "
                    "it to its shipped light/dark SVG pair. Superseded by iconUrl "
                    "when an icon has been uploaded.",
    )
    icon_key: Optional[str] = Field(
        None,
        alias="iconKey",
        description="S3 object key for an uploaded icon. Internal — clients read "
                    "iconUrl, which is derived from this.",
    )

    provider: str
    provider_name: str = Field(..., alias="providerName")
    input_modalities: List[str] = Field(..., alias="inputModalities")
    output_modalities: List[str] = Field(..., alias="outputModalities")
    max_input_tokens: int = Field(..., alias="maxInputTokens")
    max_output_tokens: Optional[int] = Field(None, alias="maxOutputTokens")
    # Access control. The AppRole record is the single source of truth: a role
    # grants a model via its own ``grantedModels``. The two fields below are
    # DERIVED from those role records on read (see ModelRoleService) and are not
    # persisted on the model item — access checks never read them.
    allowed_app_roles: List[str] = Field(
        default_factory=list,
        alias="allowedAppRoles",
        description="[DERIVED] AppRole IDs that grant this model DIRECTLY (the role lists "
                    "it in grantedModels). Editable via the admin model form, which writes "
                    "through to each role's grantedModels."
    )
    inherited_app_roles: List[str] = Field(
        default_factory=list,
        alias="inheritedAppRoles",
        description="[DERIVED, read-only] AppRole IDs that grant this model indirectly — "
                    "via a wildcard ('*') grant or via inheritance from a parent role. "
                    "Cannot be toggled from the model form; edit the role instead."
    )
    available_to_roles: List[str] = Field(
        default_factory=list,
        alias="availableToRoles",
        description="[DEPRECATED] Legacy JWT role names. Use allowedAppRoles instead."
    )
    enabled: bool
    input_price_per_million_tokens: float = Field(..., alias="inputPricePerMillionTokens")
    output_price_per_million_tokens: float = Field(..., alias="outputPricePerMillionTokens")
    cache_write_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheWritePricePerMillionTokens",
        description="Price per million tokens written to cache (Bedrock only, ~25% markup)"
    )
    cache_read_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="cacheReadPricePerMillionTokens",
        description="Price per million tokens read from cache (Bedrock only, ~90% discount)"
    )
    speech_input_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechInputPricePerMillionTokens",
        description="Price per million SPEECH input tokens (speech-to-speech models only)"
    )
    speech_output_price_per_million_tokens: Optional[float] = Field(
        None,
        alias="speechOutputPricePerMillionTokens",
        description="Price per million SPEECH output tokens (speech-to-speech models only)"
    )
    long_context_threshold_tokens: Optional[int] = Field(
        None,
        alias="longContextThresholdTokens",
        description="Prompt tokens (input + cache read + cache write) above which the long-context rates apply"
    )
    long_context_input_multiplier: Optional[float] = Field(
        None,
        alias="longContextInputMultiplier",
        description="Multiplier on the input, cache-read and cache-write rates above the threshold"
    )
    long_context_output_multiplier: Optional[float] = Field(
        None,
        alias="longContextOutputMultiplier",
        description="Multiplier on the output rate above the threshold"
    )
    long_context_max_input_tokens: Optional[int] = Field(
        None,
        alias="longContextMaxInputTokens",
        description="The window a conversation opted in to long context compacts to; above the threshold and maxInputTokens"
    )
    knowledge_cutoff_date: Optional[str] = Field(None, alias="knowledgeCutoffDate")
    supports_caching: bool = Field(
        True,
        alias="supportsCaching",
        description="Whether this model supports prompt caching. Defaults to True."
    )
    is_default: bool = Field(
        False,
        alias="isDefault",
        description="Whether this is the default model for new sessions. Only one model can be default."
    )
    is_featured: bool = Field(
        True,
        alias="isFeatured",
        description="Whether the model appears at the top level of the chat model "
                    "picker. False collapses it into the picker's 'More models' "
                    "submenu. Defaults to True so an uncurated catalog keeps showing "
                    "every model where it always has."
    )
    sort_order: Optional[int] = Field(
        None,
        alias="sortOrder",
        description="Position in the catalog, lowest first — the order the admin "
                    "list and the chat model picker show models in. Set only by "
                    "the admin reorder endpoint, never by create/update, so a "
                    "model form save can't collide with a drag. None (never "
                    "ordered, or created since the last reorder) sorts after "
                    "every ordered model, newest first."
    )
    mantle_api_mode: Optional[str] = Field(
        None,
        alias="apiMode",
        description="OpenAI-compatible API surface: 'chat' (default) or "
                    "'responses'. Selectable for provider='mantle'; forced to "
                    "'responses' for provider='bedrock-responses'. Ignored for "
                    "other providers."
    )
    mantle_region: Optional[str] = Field(
        None,
        alias="region",
        description="Region override for an OpenAI-compatible Bedrock surface "
                    "(provider='mantle' or 'bedrock-responses'). Empty -> the "
                    "app's region. Ignored for other providers."
    )
    mantle_endpoint_path: Optional[str] = Field(
        None,
        alias="mantleEndpointPath",
        description="[DEPRECATED] Bedrock Mantle endpoint path segment; retained for "
                    "backward compatibility with older records but no longer used."
    )
    supported_params: Optional[SupportedParams] = Field(
        None,
        alias="supportedParams",
        description="Per-model inference parameter capabilities."
    )
    status: ModelStatus = Field(
        ModelStatus.ACTIVE,
        description="Lifecycle — see ModelStatus. Absent on every row written before "
                    "retirement shipped, which reads as active.",
    )
    replaced_by: Optional[str] = Field(None, alias="replacedBy")
    retires_on: Optional[str] = Field(None, alias="retiresOn")
    # Not length-capped on read, for the same reason as shortDescription: a
    # stored value over the write cap must not take the /models listing down.
    retirement_note: Optional[str] = Field(None, alias="retirementNote")
    # Absent on every row written before data handling shipped: standard.
    data_handling: DataHandling = Field(DataHandling.STANDARD, alias="dataHandling")
    data_handling_notice: Optional[str] = Field(None, alias="dataHandlingNotice")

    @field_validator("data_handling", mode="before")
    @classmethod
    def _tolerate_unknown_data_handling(cls, value: object) -> object:
        # Unknown or missing reads as standard, so a bad value never drops the
        # row from the catalog (an uncataloged model runs unmetered). The
        # covered-model floor is applied on write, and again by the read below.
        if isinstance(value, str) and value in {d.value for d in DataHandling}:
            return value
        return DataHandling.STANDARD

    @computed_field(alias="effectiveDataHandling", return_type=DataHandling)  # type: ignore[prop-decorator]
    @property
    def effective_data_handling(self) -> DataHandling:
        """The stored marking with the covered-model floor applied, so a row
        written before the floor existed still reads as provider_review."""
        from apis.shared.models.data_handling import resolve_data_handling

        return resolve_data_handling(self.model_id, self.data_handling)

    @computed_field(alias="dataHandlingNoticeText", return_type=Optional[str])  # type: ignore[prop-decorator]
    @property
    def data_handling_notice_text(self) -> Optional[str]:
        """What users and admins are shown: the row's notice, else the default."""
        return effective_notice(self.effective_data_handling, self.data_handling_notice)

    @computed_field(alias="dataHandlingNoticeDigest", return_type=Optional[str])  # type: ignore[prop-decorator]
    @property
    def data_handling_notice_digest(self) -> Optional[str]:
        """Identifies the notice's wording; a user's acknowledgement records it."""
        return notice_digest(self.data_handling_notice_text)

    @field_validator("status", mode="before")
    @classmethod
    def _tolerate_unknown_status(cls, value: object) -> object:
        # A hand-edited or future status must not fail validation: a row that
        # fails to parse drops out of the catalog entirely, and a model with no
        # row runs unmetered (docs/specs/model-retirement.md §2).
        if value in (None, ""):
            return ModelStatus.ACTIVE
        if isinstance(value, str) and value not in {s.value for s in ModelStatus}:
            return ModelStatus.ACTIVE
        return value

    @field_validator("replaced_by", "retires_on", "retirement_note", mode="before")
    @classmethod
    def _blank_lifecycle_to_none(cls, value: object) -> object:
        return _blank_to_none(value)

    @computed_field(alias="iconUrl", return_type=Optional[str])  # type: ignore[prop-decorator]
    @property
    def icon_url(self) -> Optional[str]:
        """Path that serves the uploaded icon, or ``None`` when there isn't one.

        Derived rather than stored so the ``?v=`` cache-buster can never disagree
        with the key it is meant to describe. Clients choose: ``iconUrl`` first,
        then ``iconSlug``, then their own provider-name fallback.
        """
        return model_icon_url(self.id, self.icon_key)

    created_at: datetime = Field(..., alias="createdAt")
    updated_at: datetime = Field(..., alias="updatedAt")


class ModelRoleAssignment(BaseModel):
    """Role assignment info for a model. Mirrors ToolRoleAssignment."""

    role_id: str = Field(..., alias="roleId")
    display_name: str = Field(..., alias="displayName")
    grant_type: str = Field(
        ...,
        alias="grantType",
        description="'direct' (role lists the model in grantedModels), "
                    "'wildcard' (role grants '*'), or 'inherited' (a parent role grants it)",
    )
    inherited_from: Optional[str] = Field(None, alias="inheritedFrom")
    enabled: bool

    model_config = {"populate_by_name": True}
