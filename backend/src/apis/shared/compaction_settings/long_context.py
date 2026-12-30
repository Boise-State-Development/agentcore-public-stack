"""The per-conversation long-context opt-in (docs/specs/compaction-threshold-settings.md §3.11).

Some models bill a prompt past ``longContextThresholdTokens`` on a dearer rate card, and every
compaction level stays under that line. A user can opt one conversation in, for one model, when an
admin allows it: the conversation then compacts to the row's ``longContextMaxInputTokens``.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, FrozenSet, Mapping, Optional, TypeVar

from apis.shared.sessions.models import LONG_CONTEXT_ATTRIBUTE

from .models import CompactionSettings

LONG_CONTEXT_CEILING_RATIO = 0.5
#: Clears both curated lines (100k and 272k); 400k cost 16% to 61% more a turn (spec §6.2).
LONG_CONTEXT_CEILING_CAP_TOKENS = 300_000

ConfigT = TypeVar("ConfigT")


def opted_in_model_ids(row: Optional[Mapping[str, Any]]) -> FrozenSet[str]:
    """The model ids this session row's user agreed to."""
    stored = (row or {}).get(LONG_CONTEXT_ATTRIBUTE)
    return frozenset(m for m in stored if isinstance(m, str)) if isinstance(stored, (set, frozenset, list)) else frozenset()


def apply_long_context(config: ConfigT, settings: Optional[CompactionSettings]) -> ConfigT:
    """A level's ``config`` with the opt-in's trigger, which is never earlier than the level's."""
    numbers: Any = config
    cap = (settings.long_context.ceiling_cap_tokens if settings else None) or LONG_CONTEXT_CEILING_CAP_TOKENS
    return replace(
        numbers,
        ceiling_ratio=max(numbers.ceiling_ratio, LONG_CONTEXT_CEILING_RATIO),
        ceiling_cap_tokens=max(numbers.ceiling_cap_tokens, cap),
    )


def passes_line(config: Any, window: int, line: Optional[int]) -> bool:
    """Whether the opt-in's trigger is past the price line. If not, opting in would buy nothing."""
    return bool(line) and int(min(window * config.ceiling_ratio, config.ceiling_cap_tokens)) > line
