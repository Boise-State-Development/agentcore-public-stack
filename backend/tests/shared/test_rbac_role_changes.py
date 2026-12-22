"""The role-change counter: a role edit leaves every task's RBAC caches in one poll.

Prod, 2026-12-01: a system admin granted ``admin.quota`` to a role. The task
that saved it cleared its cache; two other tasks kept the old role and answered
the user's requests 403 for about seven minutes. These tests pin the fix
against moto: two ``AppRoleCache`` instances stand in for two app-api tasks
behind the load balancer, and a sweep on the *other* one drops its stale copy.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from apis.shared.rbac.cache import AppRoleCache
from apis.shared.rbac.models import AppRole, UserEffectivePermissions
from apis.shared.rbac.role_changes import (
    WatchState,
    announce_role_change,
    run_role_change_watcher,
    sweep_once,
)
from apis.shared.rbac.version import get_roles_version


def _role(scopes: list[str]) -> AppRole:
    return AppRole(
        role_id="lts_knowledge_group",
        display_name="LTS Knowledge Group",
        description="",
        jwt_role_mappings=["LTS Knowledge Group"],
        granted_admin_scopes=scopes,
        enabled=True,
    )


def _permissions(scopes: list[str]) -> UserEffectivePermissions:
    return UserEffectivePermissions(
        user_id="kb-user",
        app_roles=["lts_knowledge_group"],
        tools=[],
        models=[],
        skills=[],
        admin_scopes=scopes,
        quota_tier=None,
        resolved_at="2026-12-01T18:30:00Z",
    )


@pytest.mark.asyncio
async def test_the_counter_starts_at_zero_and_counts_up(role_repository) -> None:
    assert await role_repository.read_role_change_version() == 0

    assert await role_repository.publish_role_change() == 1
    assert await role_repository.publish_role_change() == 2
    assert await role_repository.read_role_change_version() == 2


@pytest.mark.asyncio
async def test_the_counter_item_is_not_listed_as_a_role(role_repository) -> None:
    await role_repository.create_role(_role([]))
    await role_repository.publish_role_change()

    assert [r.role_id for r in await role_repository.list_roles()] == ["lts_knowledge_group"]


@pytest.mark.asyncio
async def test_a_sweep_on_another_task_drops_its_stale_role(role_repository) -> None:
    other_task = AppRoleCache()
    await role_repository.create_role(_role([]))
    await other_task.set_role(_role([]))
    await other_task.set_user_permissions("kb-user", "fp", _permissions([]))
    state = WatchState()
    assert await sweep_once(role_repository, other_task, state) is False  # startup

    # The serving task saves the role and announces it.
    await role_repository.update_role(_role(["admin.quota"]))
    await announce_role_change(role_repository)
    assert await other_task.get_role("lts_knowledge_group") is not None  # the bug, before a poll

    assert await sweep_once(role_repository, other_task, state) is True
    assert await other_task.get_role("lts_knowledge_group") is None
    assert await other_task.get_user_permissions("kb-user", "fp") is None


@pytest.mark.asyncio
async def test_a_change_clears_twice_then_stops(role_repository) -> None:
    """The second clear drops an entry stored from a read that raced the write."""
    cache = AppRoleCache()
    state = WatchState()
    await sweep_once(role_repository, cache, state)
    await role_repository.publish_role_change()

    assert await sweep_once(role_repository, cache, state) is True
    await cache.set_role(_role([]))  # a read that raced the write lands late
    assert await sweep_once(role_repository, cache, state) is True
    assert await cache.get_role("lts_knowledge_group") is None
    assert await sweep_once(role_repository, cache, state) is False


@pytest.mark.asyncio
async def test_a_clear_also_advances_the_user_profile_watermark(role_repository) -> None:
    cache = AppRoleCache()
    state = WatchState()
    await sweep_once(role_repository, cache, state)
    await role_repository.publish_role_change()
    before = get_roles_version()

    await sweep_once(role_repository, cache, state)

    assert get_roles_version() > before


@pytest.mark.asyncio
async def test_announcing_never_fails_the_write() -> None:
    repository = AsyncMock()
    repository.publish_role_change = AsyncMock(side_effect=RuntimeError("throttled"))
    before = get_roles_version()

    await announce_role_change(repository)

    assert get_roles_version() > before


@pytest.mark.asyncio
async def test_the_watcher_is_a_no_op_without_the_table(monkeypatch) -> None:
    monkeypatch.delenv("DYNAMODB_APP_ROLES_TABLE_NAME", raising=False)

    await run_role_change_watcher()  # returns instead of polling forever
