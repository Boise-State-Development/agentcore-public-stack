"""``/compaction-preferences``, over moto (docs/specs/compaction-threshold-settings.md §3.5, §3.9, S8)."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from apis.app_api.compaction_preferences import routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.caching import config_cache
from apis.shared.compaction_settings import repository, user_prefs
from apis.shared.models.models import ManagedModel

URL = "/compaction-preferences"
USER = User(user_id="u-1", email="u1@example.edu", name="U", roles=["default"])


def _row(model_id, window, enabled=True, output="TEXT"):
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    return ManagedModel(
        id=model_id, modelId=model_id, modelName=model_id, provider="bedrock", providerName="p",
        inputModalities=["TEXT"], outputModalities=[output], maxInputTokens=window, enabled=enabled,
        inputPricePerMillionTokens=1.0, outputPricePerMillionTokens=5.0, createdAt=now, updatedAt=now,
    )


@pytest.fixture
def world(monkeypatch):
    """The client and the two tables: the admin's item and the user's."""
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    monkeypatch.setenv("DYNAMODB_MANAGED_MODELS_TABLE_NAME", "models")
    monkeypatch.setenv("DYNAMODB_USER_SETTINGS_TABLE_NAME", "user-settings")
    config_cache.get_config_cache().clear()
    user_prefs.clear_cached_levels()
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        tables = {
            name: ddb.create_table(
                TableName=name,
                KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
                AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
                BillingMode="PAY_PER_REQUEST",
            )
            for name in ("models", "user-settings")
        }
        for module in (repository, user_prefs):
            monkeypatch.setattr(module, "_table", tables.__getitem__)
        rows = [_row("wide", 1_000_000), _row("haiku", 100_000), _row("secret", 200_000), _row("off", 200_000, False),
                _row("voice", 200_000, output="SPEECH")]
        access = AsyncMock()
        access.filter_accessible_models = AsyncMock(side_effect=lambda u, ms: [m for m in ms if m.model_id != "secret"])
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[get_current_user_from_session] = lambda: USER
        with patch.object(routes, "list_all_managed_models", AsyncMock(return_value=rows)), patch.object(
            routes, "get_model_access_service", lambda: access
        ):
            yield TestClient(app), tables["models"], tables["user-settings"]
    config_cache.get_config_cache().clear()
    user_prefs.clear_cached_levels()


def _admin(table, **fields):
    key = "SYSTEM#COMPACTION"
    table.put_item(Item={"PK": key, "SK": key, "version": 1, "defaultLevel": "standard", **fields})


def _put(client, level, version=0):
    return client.put(URL, json={"level": level, "version": version})


def test_the_default_with_nothing_stored(world):
    client, _, _ = world
    body = client.get(URL).json()
    models = body.pop("models")
    assert body == {
        "level": "standard", "source": "builtin", "savedLevel": None, "defaultLevel": "standard",
        "userChoiceEnabled": True, "allowedLevels": ["sooner", "standard", "later"], "levelsApply": True, "version": 0,
    }
    # Only what this user can chat with: not a refused, disabled or speech model.
    assert {m["modelId"]: m["levels"]["later"]["ceiling"] for m in models} == {"wide": 200_000, "haiku": 60_000}


def test_a_choice_round_trips_on_its_own_item(world):
    client, _, users = world
    users.put_item(Item={"PK": "USER#u-1", "SK": "SETTINGS", "defaultModelId": "wide"})
    saved = _put(client, "later")
    assert saved.status_code == 200, saved.text
    assert (saved.json()["level"], saved.json()["source"], saved.json()["version"]) == ("later", "user", 1)
    assert client.get(URL).json() == saved.json()
    assert users.get_item(Key={"PK": "USER#u-1", "SK": "SETTINGS"})["Item"]["defaultModelId"] == "wide"


def test_picking_the_default_deletes_the_item_so_the_user_follows_it(world):
    client, models, users = world
    _put(client, "later")
    back = _put(client, "standard", 1).json()
    assert (back["level"], back["savedLevel"], back["version"]) == ("standard", None, 0)
    assert users.scan()["Items"] == []
    _admin(models, defaultLevel="sooner")
    assert client.get(URL).json()["level"] == "sooner"
    # `standard` is now a choice of its own.
    assert _put(client, "standard").json()["source"] == "user"


def test_picking_the_default_with_nothing_stored(world):
    client, _, users = world
    assert _put(client, "standard").json()["version"] == 0
    assert users.scan()["Items"] == []


def test_a_stale_version_is_409(world):
    client, _, users = world
    _put(client, "later")
    assert _put(client, "sooner").status_code == 409
    assert _put(client, "standard").status_code == 409
    assert _put(client, "sooner", 7).status_code == 409
    assert users.scan()["Items"][0]["level"] == "later"


def test_the_admin_can_turn_the_choice_off_and_the_saved_level_survives(world):
    client, models, _ = world
    _put(client, "later")
    _admin(models, userChoiceEnabled=False)
    body = client.get(URL).json()
    assert (body["level"], body["source"], body["savedLevel"]) == ("standard", "admin", "later")
    assert _put(client, "sooner", 1).status_code == 403
    _admin(models)
    assert client.get(URL).json()["level"] == "later"


def test_a_level_not_offered_is_refused(world):
    client, models, _ = world
    _put(client, "later")
    _admin(models, allowedLevels=["sooner", "standard"])
    assert client.get(URL).json()["level"] == "standard"
    assert _put(client, "later", 1).status_code == 403
    assert _put(client, "sooner", 1).json()["level"] == "sooner"


@pytest.mark.parametrize("bad", [{"defaultLevel": "whenever"}, {"defaultLevel": "later", "allowedLevels": ["sooner"]}])
def test_settings_a_turn_would_ignore_offer_no_choice(world, bad):
    client, models, _ = world
    _put(client, "later")
    _admin(models, **bad)
    body = client.get(URL).json()
    assert (body["level"], body["source"], body["userChoiceEnabled"]) == ("standard", "builtin", False)


def test_a_failed_read_is_503(world):
    client, _, _ = world
    error = ClientError({"Error": {"Code": "ThrottlingException"}}, "GetItem")
    with patch.object(routes, "load_prefs", AsyncMock(side_effect=error)):
        assert client.get(URL).status_code == 503


def test_unknown_levels_and_fields_are_422(world):
    client, _, _ = world
    assert _put(client, "never").status_code == 422
    assert client.put(URL, json={"level": "later", "version": 0, "x": 1}).status_code == 422


def test_404_while_off_but_only_after_auth(world, monkeypatch):
    client, _, _ = world
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
    assert client.get(URL).status_code == 404
    assert _put(client, "later").status_code == 404
    client.app.dependency_overrides.clear()
    assert client.get(URL).status_code == 401


@pytest.mark.asyncio
async def test_the_runtimes_read_is_cached_and_tolerates_a_bad_level(world):
    _, _, users = world
    item = {"PK": "USER#u-1", "SK": "COMPACTION_PREFS", "version": 1}
    users.put_item(Item={**item, "level": "later"})
    assert await user_prefs.load_user_level("u-1") == "later"
    users.put_item(Item={**item, "level": "never"})
    assert await user_prefs.load_user_level("u-1") == "later"
    user_prefs.clear_cached_levels()
    assert await user_prefs.load_user_level("u-1") is None
    assert (await user_prefs.load_prefs("u-1")).version == 1
    assert await user_prefs.load_user_level(None) is None
