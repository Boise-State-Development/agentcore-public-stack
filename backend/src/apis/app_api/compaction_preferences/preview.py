"""What each compaction level means on a model. Shared by the admin tab and the user's setting."""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.main_agent.session.compaction_models import CompactionConfig
from agents.main_agent.session.compaction_policy import CompactionPolicy
from apis.shared.compaction_settings.long_context import passes_line
from apis.shared.compaction_settings.models import CompactionLevel
from apis.shared.models.long_context import long_context_window
from apis.shared.models.models import ManagedModel


class PreviewThresholds(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ceiling: int
    floor: Optional[int] = None
    hard_ceiling: Optional[int] = Field(None, alias="hardCeiling")
    long_context_capped: bool = Field(False, alias="longContextCapped")


class LongContextPreview(BaseModel):
    """What a conversation opted in to long context does on the model (§3.11)."""

    model_config = ConfigDict(populate_by_name=True)

    context_window: int = Field(..., alias="contextWindow")
    ceiling: int
    floor: Optional[int] = None
    hard_ceiling: Optional[int] = Field(None, alias="hardCeiling")
    #: False when it still compacts before the price line, so the model does not offer the opt-in.
    passes_line: bool = Field(..., alias="passesLine")


class ModelPreview(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(..., alias="modelId")
    model_name: str = Field(..., alias="modelName")
    context_window: Optional[int] = Field(None, alias="contextWindow")
    levels: Dict[CompactionLevel, PreviewThresholds]
    #: Admin tab only, and only on a model with a long-context window.
    long_context: Optional[LongContextPreview] = Field(None, alias="longContext")



def _preview_long_context(record: ManagedModel, config: Optional[CompactionConfig]) -> Optional[LongContextPreview]:
    window = long_context_window(record)
    if config is None or window is None:
        return None
    policy = CompactionPolicy.resolve(config, window)
    return LongContextPreview(
        contextWindow=window,
        ceiling=policy.ceiling,
        floor=policy.floor,
        hardCeiling=policy.hard_ceiling,
        passesLine=passes_line(config, window, record.long_context_threshold_tokens),
    )


def preview_model(
    record: ManagedModel,
    configs: Dict[CompactionLevel, CompactionConfig],
    long_context: Optional[CompactionConfig] = None,
) -> ModelPreview:
    window = record.max_input_tokens
    standard = CompactionPolicy.resolve(configs[CompactionLevel.STANDARD], window)
    levels: Dict[CompactionLevel, PreviewThresholds] = {}
    for level, config in configs.items():
        policy = CompactionPolicy.resolve(config, window)
        held = policy.under_long_context(record.long_context_threshold_tokens, standard, config)
        levels[level] = PreviewThresholds(
            ceiling=held.ceiling,
            floor=held.floor,
            hardCeiling=held.hard_ceiling,
            longContextCapped=held != policy,
        )
    return ModelPreview(
        modelId=record.model_id,
        modelName=record.model_name,
        contextWindow=window,
        levels=levels,
        longContext=_preview_long_context(record, long_context),
    )
