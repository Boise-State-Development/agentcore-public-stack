"""Clear every app-api task's RBAC caches within one poll of a role change.

``AppRoleCache`` holds a role for 10 minutes and a user's resolved permissions
for 5, in memory, per process. A role write clears the cache of the task that
served it and no other, so the rest of the fleet kept answering from the old
role. Prod, 2026-12-01: a system admin granted ``admin.quota`` to a role at
18:38:35 UTC; the SPA, whose permissions call landed on the fresh task, showed
the Quotas pages, while two other tasks answered that user's requests 403 until
18:45. Signing out and back in changed nothing, because the cache key is the
user and their JWT roles, neither of which had changed.

Every authorization write now calls ``announce_role_change``, which bumps one
counter item in the app-roles table. Each app-api process runs
``run_role_change_watcher`` from its lifespan, reads that counter every
``POLL_INTERVAL_SECONDS``, and clears its own caches when it moves. The window
falls from up to ~15 minutes (a user entry filled from a role entry about to
expire) to one poll. The same pattern ends signed-out sessions on every task
(``apis/shared/sessions_bff/revocations.py``).

Off the request path by construction: nothing here runs per request, so it adds
no latency to any route. The cost is one strongly consistent GetItem per process
per poll, and one UpdateItem per admin write.

A task that read a role just before the write, and stores it just after the
watcher cleared, would keep a stale entry, so a change clears twice: when it is
seen and again on the next poll. Clearing is cheap and idempotent.

**Not covered: the AgentCore Runtime.** It resolves tool and model grants
through its own ``AppRoleCache`` and runs no watcher, so a grant reaches a turn
when that cache expires, as before. Polling from every Runtime session would
cost a read per live session per poll.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Optional

from .cache import AppRoleCache, get_app_role_cache
from .repository import AppRoleRepository
from .version import bump_roles_version

logger = logging.getLogger(__name__)

#: How long another task can keep answering from a changed role, at most.
POLL_INTERVAL_SECONDS = 5.0


async def announce_role_change(repository: AppRoleRepository) -> None:
    """Tell this process and every other one that authorization data changed.

    Call it after the write and after this process's own targeted
    invalidation. Never raises: the write has already happened, and while the
    counter cannot be written the cache TTLs bound staleness, as they did
    before.
    """
    bump_roles_version()
    try:
        await repository.publish_role_change()
    except Exception as exc:
        logger.warning(
            "Could not publish a role change to other tasks; they will pick it "
            "up when their role caches expire: %s",
            exc,
        )


@dataclass
class WatchState:
    """What one process has seen of the counter."""

    seen: Optional[int] = None
    clear_again: bool = False


async def sweep_once(
    repository: AppRoleRepository, cache: AppRoleCache, state: WatchState
) -> bool:
    """Read the counter once and clear the caches if needed. True if cleared."""
    version = await repository.read_role_change_version()
    if state.seen is None:
        # Startup: whatever this process has cached was read after any
        # earlier change, so there is nothing to clear.
        state.seen = version
        return False
    if version != state.seen:
        state.seen = version
        state.clear_again = True
        await cache.invalidate_all()
        return True
    if state.clear_again:
        state.clear_again = False
        await cache.invalidate_all()
        return True
    return False


async def run_role_change_watcher(
    *,
    repository: Optional[AppRoleRepository] = None,
    cache: Optional[AppRoleCache] = None,
    interval: float = POLL_INTERVAL_SECONDS,
) -> None:
    """Poll the role-change counter until cancelled. A no-op without the table."""
    if repository is None:
        if not os.environ.get("DYNAMODB_APP_ROLES_TABLE_NAME"):
            return
        repository = AppRoleRepository()
    cache = cache or get_app_role_cache()
    state = WatchState()
    failing = False
    while True:
        try:
            if await sweep_once(repository, cache, state):
                logger.info("Role change seen; cleared this task's RBAC caches")
            if failing:
                logger.info("Role-change counter readable again")
            failing = False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Log the first failure of a run, not every poll. While the counter
            # is unreadable the cache TTLs are the bound again.
            if not failing:
                logger.warning("Role-change counter read failed: %s", exc)
            failing = True
        await asyncio.sleep(interval)
