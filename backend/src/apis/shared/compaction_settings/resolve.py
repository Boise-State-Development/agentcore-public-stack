"""Which compaction numbers a turn runs on (docs/specs/compaction-threshold-settings.md §3.3).

Resolved per turn and returned as a **new** config. Never store the result on a session manager
or an agent: a manager is cached with its agent, and one session can be served by several.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Dict, Generic, Mapping, Optional, Tuple, TypeVar

from apis.shared.feature_flags import compaction_settings_enabled

from .long_context import apply_long_context
from .models import (
    SOURCE_ADMIN,
    SOURCE_BUILTIN,
    SOURCE_USER,
    CompactionLevel,
    CompactionSettings,
    level_numbers,
    settings_problem,
)
from .repository import load_settings, peek_settings

logger = logging.getLogger(__name__)

#: A ``CompactionConfig`` (any dataclass with the ``CompactionNumbers`` fields).
ConfigT = TypeVar("ConfigT")


@dataclass(frozen=True)
class ResolvedCompaction(Generic[ConfigT]):
    config: ConfigT
    level: CompactionLevel
    #: ``builtin``, ``admin`` or ``user``: whose choice the level is.
    level_source: str
    #: The same turn's config at ``standard``: what the long-context clamp compares against.
    standard: ConfigT
    #: What a conversation opted in to long context runs on; ``None`` while the admin does not
    #: allow it or levels have no effect (§3.11).
    long_context: Optional[ConfigT] = None
    #: False when the admin's item could not be read, so ``long_context`` is unknown, not absent.
    settings_read: bool = True


def effective_level(
    settings: Optional[CompactionSettings], user_level: Optional[str]
) -> Tuple[CompactionLevel, str]:
    """The user's level when they may choose it, else the admin's default, else ``standard``."""
    rules = settings or CompactionSettings()
    if user_level and rules.user_choice_enabled:
        try:
            level = CompactionLevel(user_level)
        except ValueError:
            level = None
        if level in rules.allowed_levels:
            return level, SOURCE_USER
    return rules.default_level, SOURCE_ADMIN if settings else SOURCE_BUILTIN


def apply_level(base: ConfigT, settings: Optional[CompactionSettings], level: CompactionLevel) -> ConfigT:
    """``base`` with ``level``'s and the admin's shared numbers. ``base`` itself when nothing changes.

    With compaction off, or in legacy mode, levels have no effect.
    """
    config: Any = base
    if not config.enabled or not config.model_relative_enabled:
        return base
    rules = settings or CompactionSettings()
    numbers = level_numbers(level, rules.levels, config)
    changes: Dict[str, Any] = rules.shared.model_dump(exclude_none=True)
    changes["ceiling_ratio"] = numbers.ceiling_ratio
    changes["ceiling_cap_tokens"] = numbers.ceiling_cap_tokens
    # The trigger when the model's window is unknown. A level may lower it, never raise it:
    # nothing says a larger prompt fits. Untouched while the cap is the deployment's own, so
    # `standard` keeps the configured threshold.
    if numbers.ceiling_cap_tokens != config.ceiling_cap_tokens:
        changes["token_threshold"] = min(config.token_threshold, numbers.ceiling_cap_tokens)
    if all(getattr(config, name) == value for name, value in changes.items()):
        return base
    return replace(config, **changes)


def _builtin(base: ConfigT) -> ResolvedCompaction[ConfigT]:
    return ResolvedCompaction(base, CompactionLevel.STANDARD, SOURCE_BUILTIN, base)


def _under_settings(
    base: ConfigT, settings: Optional[CompactionSettings], user_level: Optional[str]
) -> ResolvedCompaction[ConfigT]:
    problem = settings_problem(settings, base) if settings else None  # type: ignore[arg-type]
    if problem:
        logger.warning("Compaction settings are not usable; using the deployment's own: %s", problem)
        return _builtin(base)
    level, source = effective_level(settings, user_level)
    config: Any = apply_level(base, settings, level)
    allowed = settings is not None and settings.long_context.user_opt_in_enabled
    return ResolvedCompaction(
        config,
        level,
        source,
        apply_level(base, settings, CompactionLevel.STANDARD),
        long_context=apply_long_context(config, settings)
        if allowed and config.enabled and config.model_relative_enabled
        else None,
    )


async def resolve_compaction_config(
    base: ConfigT, *, user_level: Optional[str] = None
) -> ResolvedCompaction[ConfigT]:
    """The config a turn runs on. Never raises: any problem resolves to ``base``.

    ``user_level`` is the saved level of the user whose turn it is; pass ``None`` for an
    unattended run, which always uses the admin's default. While ``COMPACTION_SETTINGS_ENABLED``
    is off this returns ``base`` without a read. The one read goes through ``config_cache``, so
    do not await this before the first token (:func:`peek_compaction_config` is for that).
    """
    if not compaction_settings_enabled():
        return _builtin(base)
    try:
        return _under_settings(base, await load_settings(), user_level)
    except ValueError:
        # An item that does not parse stays that way until an admin saves, so it is not "unread".
        logger.warning("Compaction settings are not valid; using the deployment's own", exc_info=True)
        return _builtin(base)
    except Exception:
        logger.warning("Compaction settings unavailable; using the deployment's own", exc_info=True)
        return replace(_builtin(base), settings_read=False)


def peek_compaction_config(base: ConfigT, last_policy: Optional[Mapping[str, Any]]) -> ResolvedCompaction[ConfigT]:
    """The config for a decision made before the first token: no I/O and no wait. Never raises.

    ``last_policy`` is the conversation's stored ``compaction.policy``, whose ``level`` and
    ``levelSource`` the previous turn wrote. With the admin's item in this process's cache, a level
    the user chose is checked against it again and any other follows its default. Without it, the
    last turn's level runs on the deployment's own numbers.
    """
    if not compaction_settings_enabled():
        return _builtin(base)
    try:
        last = last_policy if isinstance(last_policy, Mapping) else {}
        known, settings = peek_settings()
        if known:
            chosen = last.get("level") if last.get("levelSource") == SOURCE_USER else None
            return _under_settings(base, settings, chosen)
        return _under_settings(base, None, last.get("level"))
    except Exception:
        logger.warning("Compaction settings unavailable; using the deployment's own", exc_info=True)
        return _builtin(base)
