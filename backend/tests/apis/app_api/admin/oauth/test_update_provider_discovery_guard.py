"""Route tests for the discovery-change guard on `PATCH /admin/oauth-providers/{id}`.

A discovery-config change requires a credential rotation, because AgentCore's
update API demands the full config and never echoes the stored client secret
back. The guard must fire on a *real* change only: clients that round-trip the
whole record resend the unchanged discovery URL on every save, and rejecting
those makes metadata-only edits (scopes, display name, icon, enabled)
impossible for any provider that has one — the admin has no way to satisfy the
rotation requirement. See `apis/app_api/admin/oauth/routes.py`.

A Microsoft connector's Entra tenant and a custom connector's client
authentication method follow the same rule, for the same reason: AgentCore must
be sent the full config, both included.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from apis.app_api.admin.oauth import routes
from apis.shared.auth.models import User
from apis.shared.oauth.agentcore_registrar import CredentialProviderInfo
from apis.shared.oauth.models import (
    OAuthProvider,
    OAuthProviderType,
    OAuthProviderUpdate,
)

_DISCOVERY_URL = "https://boisestate.instructure.com/.well-known/openid-configuration"


def _admin() -> User:
    return User(
        email="admin@example.edu",
        user_id="u1",
        name="Admin",
        roles=["system_admin"],
        raw_token="admin-tok",
    )


def _provider(**overrides) -> OAuthProvider:
    defaults = dict(
        provider_id="canvas-faculty",
        display_name="Canvas (Faculty)",
        provider_type=OAuthProviderType.CANVAS,
        scopes=["url:GET|/api/v1/courses"],
        allowed_roles=["faculty"],
        oauth_discovery_url=_DISCOVERY_URL,
        credential_provider_arn="arn:aws:bedrock-agentcore:us-west-2:1:provider/canvas",
    )
    defaults.update(overrides)
    return OAuthProvider(**defaults)


class _FakeProviderRepo:
    """Minimal stand-in for `OAuthProviderRepository`.

    `apply_metadata_update` mirrors the real repository closely enough for
    the guard's purposes: it copies the populated fields onto the record and
    stamps `updated_at`.
    """

    def __init__(self, provider: OAuthProvider | None):
        self._provider = provider
        self.metadata_updates: list[OAuthProviderUpdate] = []

    async def get_provider(self, provider_id: str) -> OAuthProvider | None:
        return self._provider

    async def apply_metadata_update(
        self, provider_id: str, updates: OAuthProviderUpdate
    ) -> OAuthProvider | None:
        self.metadata_updates.append(updates)
        if self._provider is None:
            return None
        if updates.scopes is not None:
            self._provider.scopes = updates.scopes
        if updates.display_name is not None:
            self._provider.display_name = updates.display_name
        if updates.oauth_discovery_url is not None:
            self._provider.oauth_discovery_url = updates.oauth_discovery_url
        if updates.tenant_id is not None:
            self._provider.tenant_id = updates.tenant_id or None
        if updates.client_authentication_method is not None:
            self._provider.client_authentication_method = (
                updates.client_authentication_method or None
            )
        self._provider.updated_at = "2026-09-10T00:00:00Z"
        return self._provider

    async def put_provider(self, provider: OAuthProvider) -> None:
        self._provider = provider


class _FakeRegistrar:
    def __init__(self):
        self.update_calls: list[dict] = []

    def update_credential_provider(self, **kwargs) -> CredentialProviderInfo:
        self.update_calls.append(kwargs)
        return CredentialProviderInfo(
            provider_id=kwargs["provider_id"],
            vendor="CustomOauth2",
            credential_provider_arn="arn:aws:bedrock-agentcore:us-west-2:1:provider/new",
            client_secret_arn="arn:aws:secretsmanager:us-west-2:1:secret/new",
            callback_url="https://example.edu/auth/callback",
        )


async def _update(updates: OAuthProviderUpdate, repo, registrar):
    return await routes.update_provider(
        provider_id="canvas-faculty",
        updates=updates,
        admin=_admin(),
        provider_repo=repo,
        registrar=registrar,
    )


class TestDiscoveryGuard:
    @pytest.mark.asyncio
    async def test_unchanged_discovery_url_allows_metadata_only_edit(self):
        """The SPA resends the discovery URL verbatim; that must not 400."""
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(
                display_name="Canvas (Faculty)",
                scopes=["url:GET|/api/v1/courses", "url:GET|/api/v1/users/:id"],
                oauth_discovery_url=_DISCOVERY_URL,
            ),
            repo,
            registrar,
        )

        assert response.scopes == [
            "url:GET|/api/v1/courses",
            "url:GET|/api/v1/users/:id",
        ]
        # No AgentCore call — nothing about the credential config changed.
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_scopes_only_edit_succeeds(self):
        """The documented workaround payload — no discovery field at all."""
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(scopes=["url:GET|/api/v1/courses"]), repo, registrar
        )

        assert response.scopes == ["url:GET|/api/v1/courses"]
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_changed_discovery_url_without_credentials_still_400s(self):
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(
                OAuthProviderUpdate(
                    oauth_discovery_url="https://other.example.edu/.well-known/openid-configuration"
                ),
                repo,
                registrar,
            )

        assert exc.value.status_code == 400
        assert "credential rotation" in exc.value.detail
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_unchanged_metadata_dict_allows_metadata_only_edit(self):
        """Same rule for the explicit-metadata flavor of the discovery config."""
        metadata = {"issuer": "https://idp.example.edu", "authorization_endpoint": "/a"}
        repo = _FakeProviderRepo(
            _provider(oauth_discovery_url=None, authorization_server_metadata=metadata)
        )
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(
                scopes=["openid"],
                authorization_server_metadata=dict(metadata),
            ),
            repo,
            registrar,
        )

        assert response.scopes == ["openid"]
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_changed_metadata_dict_without_credentials_still_400s(self):
        repo = _FakeProviderRepo(
            _provider(
                oauth_discovery_url=None,
                authorization_server_metadata={"issuer": "https://idp.example.edu"},
            )
        )
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(
                OAuthProviderUpdate(
                    authorization_server_metadata={"issuer": "https://new.example.edu"}
                ),
                repo,
                registrar,
            )

        assert exc.value.status_code == 400
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_changed_discovery_url_with_rotation_reaches_agentcore(self):
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()
        new_url = "https://other.example.edu/.well-known/openid-configuration"

        response = await _update(
            OAuthProviderUpdate(
                client_id="new-client",
                client_secret="new-secret",
                oauth_discovery_url=new_url,
            ),
            repo,
            registrar,
        )

        assert len(registrar.update_calls) == 1
        assert registrar.update_calls[0]["discovery_url"] == new_url
        assert registrar.update_calls[0]["client_id"] == "new-client"
        assert response.callback_url == "https://example.edu/auth/callback"

    @pytest.mark.asyncio
    async def test_rotation_alone_carries_the_existing_discovery_url_forward(self):
        """AgentCore needs the full config, so the stored URL is resent."""
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()

        await _update(
            OAuthProviderUpdate(client_id="new-client", client_secret="new-secret"),
            repo,
            registrar,
        )

        assert len(registrar.update_calls) == 1
        assert registrar.update_calls[0]["discovery_url"] == _DISCOVERY_URL


_TENANT_ID = "11111111-2222-3333-4444-555555555555"


def _microsoft_provider(**overrides) -> OAuthProvider:
    defaults = dict(
        provider_id="canvas-faculty",
        display_name="Azure DevOps",
        provider_type=OAuthProviderType.MICROSOFT,
        scopes=["499b84ac-1321-427f-aa17-267ca6975798/user_impersonation"],
        allowed_roles=["staff"],
        oauth_discovery_url=None,
        tenant_id=_TENANT_ID,
        credential_provider_arn="arn:aws:bedrock-agentcore:us-west-2:1:provider/ado",
    )
    defaults.update(overrides)
    return OAuthProvider(**defaults)


class TestTenantGuard:
    @pytest.mark.asyncio
    async def test_unchanged_tenant_allows_metadata_only_edit(self):
        repo = _FakeProviderRepo(_microsoft_provider())
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(display_name="Azure DevOps (Boise State)", tenant_id=_TENANT_ID),
            repo,
            registrar,
        )

        assert response.display_name == "Azure DevOps (Boise State)"
        assert response.tenant_id == _TENANT_ID
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_unset_tenant_resent_blank_is_not_a_change(self):
        """The form sends `""` for an empty tenant field; nothing changed."""
        repo = _FakeProviderRepo(_microsoft_provider(tenant_id=None))
        registrar = _FakeRegistrar()

        await _update(OAuthProviderUpdate(scopes=["openid"], tenant_id=""), repo, registrar)

        assert registrar.update_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("new_tenant", ["contoso.onmicrosoft.com", ""])
    async def test_changed_tenant_without_credentials_400s(self, new_tenant):
        repo = _FakeProviderRepo(_microsoft_provider())
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(OAuthProviderUpdate(tenant_id=new_tenant), repo, registrar)

        assert exc.value.status_code == 400
        assert "credential rotation" in exc.value.detail
        assert registrar.update_calls == []

    @pytest.mark.asyncio
    async def test_changed_tenant_with_rotation_reaches_agentcore(self):
        repo = _FakeProviderRepo(_microsoft_provider())
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(
                client_id="new-client",
                client_secret="new-secret",
                tenant_id="contoso.onmicrosoft.com",
            ),
            repo,
            registrar,
        )

        assert registrar.update_calls[0]["tenant_id"] == "contoso.onmicrosoft.com"
        assert response.tenant_id == "contoso.onmicrosoft.com"

    @pytest.mark.asyncio
    async def test_rotation_alone_carries_the_existing_tenant_forward(self):
        repo = _FakeProviderRepo(_microsoft_provider())
        registrar = _FakeRegistrar()

        await _update(
            OAuthProviderUpdate(client_id="new-client", client_secret="new-secret"),
            repo,
            registrar,
        )

        assert registrar.update_calls[0]["tenant_id"] == _TENANT_ID

    @pytest.mark.asyncio
    async def test_tenant_on_a_non_microsoft_provider_400s(self):
        repo = _FakeProviderRepo(_provider())
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(
                OAuthProviderUpdate(
                    client_id="c", client_secret="s", tenant_id=_TENANT_ID
                ),
                repo,
                registrar,
            )

        assert exc.value.status_code == 400
        assert "microsoft" in exc.value.detail
        assert registrar.update_calls == []


class TestClientAuthenticationMethodGuard:
    @pytest.mark.asyncio
    async def test_rotation_alone_carries_the_existing_method_forward(self):
        """Dropping it would silently put the connector back on Basic."""
        repo = _FakeProviderRepo(
            _provider(client_authentication_method="CLIENT_SECRET_POST")
        )
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(client_id="new-client", client_secret="new-secret"),
            repo,
            registrar,
        )

        assert (
            registrar.update_calls[0]["client_authentication_method"]
            == "CLIENT_SECRET_POST"
        )
        assert response.client_authentication_method == "CLIENT_SECRET_POST"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("stored", "resent"), [("CLIENT_SECRET_POST", "CLIENT_SECRET_POST"), (None, "")]
    )
    async def test_unchanged_method_allows_metadata_only_edit(self, stored, resent):
        repo = _FakeProviderRepo(_provider(client_authentication_method=stored))
        registrar = _FakeRegistrar()

        await _update(
            OAuthProviderUpdate(scopes=["openid"], client_authentication_method=resent),
            repo,
            registrar,
        )

        assert registrar.update_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("new_method", ["CLIENT_SECRET_BASIC", ""])
    async def test_changed_method_without_credentials_400s(self, new_method):
        repo = _FakeProviderRepo(
            _provider(client_authentication_method="CLIENT_SECRET_POST")
        )
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(
                OAuthProviderUpdate(client_authentication_method=new_method),
                repo,
                registrar,
            )

        assert exc.value.status_code == 400
        assert "credential rotation" in exc.value.detail
        assert registrar.update_calls == []
        assert repo.metadata_updates == []

    @pytest.mark.asyncio
    async def test_clearing_with_rotation_goes_back_to_the_default(self):
        repo = _FakeProviderRepo(
            _provider(client_authentication_method="CLIENT_SECRET_POST")
        )
        registrar = _FakeRegistrar()

        response = await _update(
            OAuthProviderUpdate(
                client_id="c", client_secret="s", client_authentication_method=""
            ),
            repo,
            registrar,
        )

        assert registrar.update_calls[0]["client_authentication_method"] is None
        assert response.client_authentication_method is None

    @pytest.mark.asyncio
    async def test_method_on_a_built_in_vendor_400s(self):
        repo = _FakeProviderRepo(_microsoft_provider())
        registrar = _FakeRegistrar()

        with pytest.raises(HTTPException) as exc:
            await _update(
                OAuthProviderUpdate(
                    client_id="c",
                    client_secret="s",
                    client_authentication_method="CLIENT_SECRET_POST",
                ),
                repo,
                registrar,
            )

        assert exc.value.status_code == 400
        assert registrar.update_calls == []
