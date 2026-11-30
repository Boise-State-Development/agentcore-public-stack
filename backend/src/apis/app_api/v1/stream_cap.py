"""Per-key cap on open ``/v1`` model calls (spec §5.8, default 8).

A crowd-out guard against one user's subagent fan-out, not a budget control
(quota is that). shortcut: counted per app-api task, so the real cap is this
times the task count; move the count next to the rate counter in DynamoDB if
that ever matters.

A place is released when the call finishes, and also when the response body
that holds it is garbage-collected (``bind``). A streaming response Starlette
never iterates (the client left before ``http.response.start``) never runs
its generator's ``finally``; without the second path that place would be gone
until the task restarts.
"""

import threading
import weakref
from typing import Callable, Dict

from .errors import refusal

MAX_OPEN_CALLS_PER_KEY = 8


class StreamCap:
    def __init__(self, limit: int = MAX_OPEN_CALLS_PER_KEY) -> None:
        self.limit = limit
        self._open: Dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, key_id: str) -> Callable[[], None]:
        """Take a place for ``key_id`` or raise a 429 refusal. Release is idempotent."""
        with self._lock:
            current = self._open.get(key_id, 0)
            if current >= self.limit:
                raise refusal(
                    429,
                    "too_many_open_calls",
                    f"Too many requests open for this API key (max {self.limit}). "
                    "Wait for one to finish.",
                    retry_after="1",
                )
            self._open[key_id] = current + 1

        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                remaining = self._open.get(key_id, 1) - 1
                if remaining > 0:
                    self._open[key_id] = remaining
                else:
                    self._open.pop(key_id, None)

        return release

    def open_for(self, key_id: str) -> int:
        with self._lock:
            return self._open.get(key_id, 0)


def bind(holder: object, release: Callable[[], None]) -> None:
    """Also release when ``holder`` (a response body iterator) is collected."""
    weakref.finalize(holder, release)


_cap = StreamCap()


def get_stream_cap() -> StreamCap:
    return _cap


def reset_for_tests() -> None:
    global _cap
    _cap = StreamCap()
