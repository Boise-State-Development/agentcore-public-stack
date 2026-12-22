"""Standing threads are opt-in while in development, and need the quiet watcher (chief-of-staff-thread.md §12)."""

import pytest

from apis.shared.feature_flags import standing_threads_enabled


@pytest.mark.parametrize(
    "proactive,threads,expected",
    [
        ("true", None, False),
        ("true", "", False),
        ("true", "false", False),
        ("true", "yes", False),
        ("true", "1", False),
        ("true", "true", True),
        ("true", " TRUE ", True),
        (None, "true", False),
        ("", "true", False),
        ("false", "true", False),
    ],
)
def test_on_only_when_both_are_explicitly_enabled(monkeypatch, proactive, threads, expected):
    for name, value in (("PROACTIVE_RUNS_ENABLED", proactive), ("STANDING_THREADS_ENABLED", threads)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    assert standing_threads_enabled() is expected
