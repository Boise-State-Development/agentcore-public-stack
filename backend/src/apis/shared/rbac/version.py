"""Process-wide monotonic counter for role-mutation invalidation.

Caches that hold authorization-relevant state (most importantly, the
user-profile cache in ``apis.shared.auth.dependencies``) tag each entry
with the watermark value that was current at the time it was stored.
On read, a cached entry is treated as a miss whenever the watermark has
advanced past the entry's tag. Callers that mutate roles or otherwise
need to invalidate authorization caches call :func:`bump_roles_version`.

This is an in-process counter. Other app-api tasks learn of a mutation
from the shared counter in ``role_changes.py``: the writer calls
``announce_role_change`` (which bumps this watermark too), and each task's
``run_role_change_watcher`` clears its ``AppRoleCache`` when the shared
counter moves, which bumps this watermark there as well.

The module exposes a small, thread-safe API:

* :func:`get_roles_version` — read the current value
* :func:`bump_roles_version` — increment and return the new value
"""

from __future__ import annotations

import itertools
import threading

# Start at 1 so any "0" sentinel a caller stores is automatically considered
# stale on the first comparison.
_counter = itertools.count(1)
_value: int = next(_counter)
_lock = threading.Lock()


def get_roles_version() -> int:
    """Return the current watermark value."""
    return _value


def bump_roles_version() -> int:
    """Advance the watermark and return the new value.

    Thread-safe. Multiple concurrent callers each receive a distinct value;
    no updates are lost.
    """
    global _value
    with _lock:
        _value = next(_counter)
        return _value
