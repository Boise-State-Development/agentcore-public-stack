"""What each compaction level means on a model. Shared by the admin tab and the user's setting."""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.main_agent.session.compaction_models import CompactionConfig
from agents.main_agent.session.compaction_policy import CompactionPolicy
from apis.shared.compaction_settings.models import CompactionLevel
from apis.shared.models.models import ManagedModel


class PreviewThresholds(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ceiling: int
    floor: Optional[int] = None
    hard_ceiling: Optional[int] = Field(None, alias="hardCeiling")
    long_context_capped: bool = Field(False, alias="longContextCapped")


class ModelPreview(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(..., alias="modelId")
    model_name: str = Field(..., alias="modelName")
    context_window: Optional[int] = Field(None, alias="contextWindow")
    levels: Dict[CompactionLevel, PreviewThresholds]


def preview_model(record: ManagedModel, configs: Dict[CompactionLevel, CompactionConfig]) -> ModelPreview:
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
        modelId=record.model_id, modelName=record.model_name, contextWindow=window, levels=levels
    )
