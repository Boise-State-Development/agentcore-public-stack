"""Compaction settings: the admin's item, the built-in levels and the validation rules.

docs/specs/compaction-threshold-settings.md §3. A **level** moves *when* compaction fires
(its ceiling ratio and cap); how deep a cut goes is shared by every level. ``standard`` has no
numbers here on purpose: they come from the deployment's environment and ``Defaults``, through
the ``CompactionConfig`` the caller passes in, so a deployment that overrode a variable keeps
that override as its ``standard``.

Stdlib and pydantic only. ``apis.shared`` must not import ``agents``, so the config is typed by
the fields this module reads (:class:`CompactionNumbers`).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Protocol, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CompactionLevel(str, Enum):
    SOONER = "sooner"
    STANDARD = "standard"
    LATER = "later"


#: Lowest ceiling to highest. The order validation holds the numbers to.
LEVEL_ORDER: Tuple[CompactionLevel, ...] = (
    CompactionLevel.SOONER,
    CompactionLevel.STANDARD,
    CompactionLevel.LATER,
)

SOURCE_BUILTIN = "builtin"
SOURCE_ADMIN = "admin"
SOURCE_USER = "user"


class CompactionNumbers(Protocol):
    """The ``CompactionConfig`` fields a level or a shared override can change."""

    enabled: bool
    model_relative_enabled: bool
    token_threshold: int
    protected_turns: int
    ceiling_ratio: float
    ceiling_cap_tokens: int
    floor_ratio: float
    hard_ceiling_ratio: float
    hard_ceiling_multiplier: float


@dataclass(frozen=True)
class LevelNumbers:
    """A level's trigger: ``min(window * ceiling_ratio, ceiling_cap_tokens)``."""

    ceiling_ratio: float
    ceiling_cap_tokens: int


#: Measured in the spec's §6.1. ``sooner`` takes 0.4 of the window, not less: at 0.25 a 100k-window
#: model cut every few turns, and re-writing the cached history cost more than the shorter prompt
#: saved in a fast conversation. ``standard`` is absent: see the docstring.
BUILTIN_LEVELS: Dict[CompactionLevel, LevelNumbers] = {
    CompactionLevel.SOONER: LevelNumbers(0.4, 50_000),
    CompactionLevel.LATER: LevelNumbers(0.6, 200_000),
}


class _Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class LevelOverride(_Camel):
    """An admin's numbers for one level. An unset field keeps the deployment's."""

    ceiling_ratio: Optional[float] = Field(None, alias="ceilingRatio", ge=0.1, le=0.65)
    # Below ~20k a normal system prompt and tool list leave no room for history.
    ceiling_cap_tokens: Optional[int] = Field(None, alias="ceilingCapTokens", ge=20_000, le=500_000)


class SharedOverride(_Camel):
    """An admin's numbers for every level. An unset field keeps the deployment's."""

    floor_ratio: Optional[float] = Field(None, alias="floorRatio", ge=0.1, le=0.6)
    # Headroom under the window for the turn's own output and tool results.
    hard_ceiling_ratio: Optional[float] = Field(None, alias="hardCeilingRatio", gt=0.1, le=0.9)
    hard_ceiling_multiplier: Optional[float] = Field(None, alias="hardCeilingMultiplier", ge=1.1, le=3.0)
    protected_turns: Optional[int] = Field(None, alias="protectedTurns", ge=1, le=10)


class LongContextSettings(_Camel):
    """Whether a user may take one conversation past a model's long-prompt price line (§3.11)."""

    user_opt_in_enabled: bool = Field(False, alias="userOptInEnabled")
    # Unset is the built-in cap. Below 100k it would clear no model's line.
    ceiling_cap_tokens: Optional[int] = Field(None, alias="ceilingCapTokens", ge=100_000, le=500_000)

    def stored(self) -> Dict[str, Any]:
        """The fields to write, empty while everything is at its default."""
        return self.model_dump(by_alias=True, exclude_defaults=True)


class CompactionSettings(_Camel):
    """The deployment-wide item. The field defaults are the behaviour with no item."""

    default_level: CompactionLevel = Field(CompactionLevel.STANDARD, alias="defaultLevel")
    user_choice_enabled: bool = Field(True, alias="userChoiceEnabled")
    allowed_levels: List[CompactionLevel] = Field(default_factory=lambda: list(LEVEL_ORDER), alias="allowedLevels")
    levels: Dict[CompactionLevel, LevelOverride] = Field(default_factory=dict)
    shared: SharedOverride = Field(default_factory=SharedOverride)
    long_context: LongContextSettings = Field(default_factory=LongContextSettings, alias="longContext")
    #: 0 means no item is stored.
    version: int = Field(0, ge=0)
    updated_at: Optional[str] = Field(None, alias="updatedAt")
    updated_by: Optional[str] = Field(None, alias="updatedBy")

    @field_validator("allowed_levels")
    @classmethod
    def _in_level_order(cls, value: List[CompactionLevel]) -> List[CompactionLevel]:
        return [level for level in LEVEL_ORDER if level in value]

    def overrides(self) -> Dict[str, Any]:
        """The advanced numbers that are set, as stored: no nulls and no empty maps."""
        levels = {
            level.value: numbers
            for level in LEVEL_ORDER
            if level in self.levels
            and (numbers := self.levels[level].model_dump(by_alias=True, exclude_none=True))
        }
        shared = self.shared.model_dump(by_alias=True, exclude_none=True)
        return {**({"levels": levels} if levels else {}), **({"shared": shared} if shared else {})}


def level_numbers(
    level: CompactionLevel, levels: Mapping[CompactionLevel, LevelOverride], base: CompactionNumbers
) -> LevelNumbers:
    """The numbers ``level`` runs on: the admin's, else the deployment's.

    A built-in ``sooner`` or ``later`` never crosses ``standard``, so a deployment whose own
    ``standard`` is unusually low or high still has levels that mean what they say.
    """
    own = levels.get(CompactionLevel.STANDARD) or LevelOverride()
    standard = LevelNumbers(
        base.ceiling_ratio if own.ceiling_ratio is None else own.ceiling_ratio,
        base.ceiling_cap_tokens if own.ceiling_cap_tokens is None else own.ceiling_cap_tokens,
    )
    if level is CompactionLevel.STANDARD:
        return standard
    pick = min if level is CompactionLevel.SOONER else max
    builtin = BUILTIN_LEVELS[level]
    own = levels.get(level) or LevelOverride()
    return LevelNumbers(
        pick(builtin.ceiling_ratio, standard.ceiling_ratio) if own.ceiling_ratio is None else own.ceiling_ratio,
        pick(builtin.ceiling_cap_tokens, standard.ceiling_cap_tokens)
        if own.ceiling_cap_tokens is None
        else own.ceiling_cap_tokens,
    )


def settings_problem(settings: CompactionSettings, base: CompactionNumbers) -> Optional[str]:
    """Why ``settings`` cannot be used, or ``None``. The one rule, for writes and for reads.

    Field ranges are on the models; this holds what spans fields. The number checks run only
    when the admin set a number, so an unusual environment never invalidates a plain item.
    """
    if settings.default_level not in settings.allowed_levels:
        return "The levels users may pick must include the default level."
    if not settings.overrides():
        return None
    resolved = [level_numbers(level, settings.levels, base) for level in LEVEL_ORDER]
    for (lower_level, lower), (higher_level, higher) in zip(
        zip(LEVEL_ORDER, resolved), list(zip(LEVEL_ORDER, resolved))[1:]
    ):
        if lower.ceiling_ratio > higher.ceiling_ratio or lower.ceiling_cap_tokens > higher.ceiling_cap_tokens:
            return f"'{lower_level.value}' must not trigger after '{higher_level.value}'."
    hard = settings.shared.hard_ceiling_ratio
    hard = base.hard_ceiling_ratio if hard is None else hard
    if any(numbers.ceiling_ratio >= hard for numbers in resolved):
        return "Every level's ceiling ratio must be below the hard ceiling ratio."
    return None
