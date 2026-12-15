"""User status is the admin's to set, and sign-in never clears it (GitHub issue #797).

A suspended user's API key is refused by the guard. That only holds if nothing
else writes ``status`` back to ``active``: sign-in rebuilds the whole profile as
``ACTIVE`` and full-replaces the row, so these tests pin that the stored status
survives it, including when the admin's write lands between sign-in's read and
its write.
"""

import pytest

from apis.shared.users.models import UserProfile, UserStatus


def _profile(user_id="u1", **kw):
    defaults = dict(
        user_id=user_id, email="alice@example.com", name="Alice",
        email_domain="example.com", created_at="2026-01-01T00:00:00Z",
        last_login_at="2026-01-01T00:00:00Z", status=UserStatus.ACTIVE,
    )
    defaults.update(kw)
    return UserProfile(**defaults)


def _raw(repo, user_id="u1"):
    return repo.table.get_item(Key={"PK": f"USER#{user_id}", "SK": "PROFILE"})["Item"]


class TestSetStatus:
    @pytest.mark.asyncio
    async def test_writes_status_and_the_status_index_key(self, user_repository):
        await user_repository.create_user(_profile())

        updated = await user_repository.set_status("u1", UserStatus.SUSPENDED)

        assert updated.status == UserStatus.SUSPENDED
        item = _raw(user_repository)
        assert item["status"] == "suspended"
        assert item["GSI3PK"] == "STATUS#suspended"
        assert item["name"] == "Alice"  # nothing else touched

    @pytest.mark.asyncio
    async def test_a_suspended_user_lists_under_suspended_only(self, user_repository):
        await user_repository.create_user(_profile())
        await user_repository.set_status("u1", UserStatus.SUSPENDED)

        suspended, _ = await user_repository.list_users_by_status("suspended")
        active, _ = await user_repository.list_users_by_status("active")

        assert [u.user_id for u in suspended] == ["u1"]
        assert active == []

    @pytest.mark.asyncio
    async def test_a_missing_user_is_none_and_no_row_is_created(self, user_repository):
        assert await user_repository.set_status("ghost", UserStatus.SUSPENDED) is None
        assert await user_repository.get_user("ghost") is None


class TestSignInKeepsStatus:
    @pytest.mark.asyncio
    async def test_upsert_keeps_a_suspension(self, user_repository):
        await user_repository.create_user(_profile())
        await user_repository.set_status("u1", UserStatus.SUSPENDED)

        _, is_new = await user_repository.upsert_user(
            _profile(name="Alice v2", last_login_at="2026-02-01T00:00:00Z")
        )

        stored = await user_repository.get_user("u1")
        assert is_new is False
        assert stored.status == UserStatus.SUSPENDED
        assert stored.name == "Alice v2"  # the rest of sign-in's update still lands
        assert _raw(user_repository)["GSI3PK"] == "STATUS#suspended"

    @pytest.mark.asyncio
    async def test_jwt_sync_keeps_a_suspension(self, user_repository):
        from apis.shared.users.sync import UserSyncService

        await user_repository.create_user(_profile())
        await user_repository.set_status("u1", UserStatus.SUSPENDED)

        await UserSyncService(user_repository).sync_from_jwt(
            {"sub": "u1", "email": "alice@example.com", "name": "Alice"}
        )

        assert (await user_repository.get_user("u1")).status == UserStatus.SUSPENDED

    @pytest.mark.asyncio
    async def test_unsuspend_then_sign_in_stays_active(self, user_repository):
        await user_repository.create_user(_profile())
        await user_repository.set_status("u1", UserStatus.SUSPENDED)
        await user_repository.set_status("u1", UserStatus.ACTIVE)

        await user_repository.upsert_user(_profile(name="Alice v2"))

        assert (await user_repository.get_user("u1")).status == UserStatus.ACTIVE

    @pytest.mark.asyncio
    async def test_a_suspension_between_sign_ins_read_and_write_survives(self, user_repository, monkeypatch):
        """Sign-in read ``active``; the admin suspends before sign-in writes."""
        await user_repository.create_user(_profile())
        real_get = user_repository.get_user
        calls = {"n": 0}

        async def stale_then_real(user_id):
            calls["n"] += 1
            if calls["n"] == 1:
                stale = await real_get(user_id)  # reads active...
                await user_repository.set_status(user_id, UserStatus.SUSPENDED)  # ...then the admin acts
                return stale
            return await real_get(user_id)

        monkeypatch.setattr(user_repository, "get_user", stale_then_real)

        await user_repository.upsert_user(_profile(name="Alice v2"))

        monkeypatch.setattr(user_repository, "get_user", real_get)
        stored = await user_repository.get_user("u1")
        assert stored.status == UserStatus.SUSPENDED
        assert stored.name == "Alice v2"

    @pytest.mark.asyncio
    async def test_a_legacy_row_with_no_status_attribute_still_updates(self, user_repository):
        await user_repository.create_user(_profile())
        user_repository.table.update_item(
            Key={"PK": "USER#u1", "SK": "PROFILE"}, UpdateExpression="REMOVE #s",
            ExpressionAttributeNames={"#s": "status"},
        )

        await user_repository.upsert_user(_profile(name="Alice v2"))

        stored = await user_repository.get_user("u1")
        assert stored.name == "Alice v2"
        assert stored.status == UserStatus.ACTIVE
