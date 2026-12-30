"""A catalog row's second window: what a conversation opted in to long context compacts to.

docs/specs/compaction-threshold-settings.md §3.11. ``maxInputTokens`` is held at the price line so
that nobody crosses it unasked; ``longContextMaxInputTokens`` is the window past it. Stdlib only.
"""

from __future__ import annotations

from typing import Any, Optional


def _tokens(record: Any, name: str) -> Optional[int]:
    value = getattr(record, name, None)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def long_context_window_problem(
    window: Optional[int], line: Optional[int], max_input_tokens: Optional[int]
) -> Optional[str]:
    """Why a catalog row cannot carry this long-context window, or ``None``."""
    if not window:
        return None
    if not line:
        return "A long-context window needs a long-context threshold."
    if window <= line or window <= (max_input_tokens or 0):
        return "The long-context window must be above both the long-context threshold and the maximum input tokens."
    return None


def long_context_window(record: Any) -> Optional[int]:
    """The window an opted-in conversation compacts to on this model, ``None`` when it has none."""
    window = _tokens(record, "long_context_max_input_tokens")
    problem = long_context_window_problem(
        window, _tokens(record, "long_context_threshold_tokens"), _tokens(record, "max_input_tokens")
    )
    return None if problem else window
