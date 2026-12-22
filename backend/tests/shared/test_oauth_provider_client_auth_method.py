"""A custom connector's client authentication method on the models and record."""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from apis.shared.oauth.models import (
    OAuthProvider,
    OAuthProviderCreate,
    OAuthProviderType,
    OAuthProviderUpdate,
)
from apis.shared.oauth.provider_repository import OAuthProviderRepository

_DISCOVERY = "https://idp.example.edu/.well-known/oauth-authorization-server"


def _create(**overrides) -> OAuthProviderCreate:
    data = dict(
        provider_id="smartsheet",
        display_name="Smartsheet",
        provider_type=OAuthProviderType.CUSTOM,
        client_id="cid",
        client_secret="sec",
        oauth_discovery_url=_DISCOVERY,
    )
    data.update(overrides)
    return OAuthProviderCreate(**data)


def _provider(method: str | None) -> OAuthProvider:
    return OAuthProvider(
        provider_id="smartsheet",
        display_name="Smartsheet",
        provider_type=OAuthProviderType.CUSTOM,
        scopes=[],
        allowed_roles=[],
        oauth_discovery_url=_DISCOVERY,
        client_authentication_method=method,
    )


@pytest.mark.parametrize("method", ["CLIENT_SECRET_BASIC", "CLIENT_SECRET_POST"])
def test_create_accepts_supported_methods(method):
    created = _create(client_authentication_method=method)
    assert created.client_authentication_method == method


@pytest.mark.parametrize("unset", [None, ""])
def test_create_blank_is_unset(unset):
    assert _create(client_authentication_method=unset).client_authentication_method is None


@pytest.mark.parametrize("bad", ["client_secret_post", "PRIVATE_KEY_JWT"])
def test_unsupported_methods_are_rejected(bad):
    with pytest.raises(ValidationError):
        _create(client_authentication_method=bad)
    with pytest.raises(ValidationError):
        OAuthProviderUpdate(client_authentication_method=bad)


def test_create_rejects_a_built_in_vendor():
    with pytest.raises(ValidationError, match="only valid for custom"):
        _create(
            provider_type=OAuthProviderType.GOOGLE,
            oauth_discovery_url=None,
            client_authentication_method="CLIENT_SECRET_POST",
        )


def test_round_trips_through_dynamo():
    item = _provider("CLIENT_SECRET_POST").to_dynamo_item()
    restored = OAuthProvider.from_dynamo_item(item)
    assert restored.client_authentication_method == "CLIENT_SECRET_POST"


def test_record_written_before_the_field_reads_as_unset():
    item = _provider(None).to_dynamo_item()
    del item["clientAuthenticationMethod"]
    assert OAuthProvider.from_dynamo_item(item).client_authentication_method is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("update", "expected"),
    [
        (None, "CLIENT_SECRET_POST"),
        ("", None),
        ("CLIENT_SECRET_BASIC", "CLIENT_SECRET_BASIC"),
    ],
)
async def test_repository_applies_the_update(monkeypatch, update, expected):
    repo = OAuthProviderRepository.__new__(OAuthProviderRepository)

    async def get_provider(provider_id):
        return _provider("CLIENT_SECRET_POST")

    table = MagicMock()
    monkeypatch.setattr(repo, "get_provider", get_provider)
    monkeypatch.setattr(repo, "_table", table, raising=False)

    updated = await repo.apply_metadata_update(
        "smartsheet", OAuthProviderUpdate(client_authentication_method=update)
    )

    assert updated.client_authentication_method == expected
    assert table.put_item.call_args.kwargs["Item"]["clientAuthenticationMethod"] == expected
