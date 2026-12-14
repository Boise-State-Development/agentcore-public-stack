"""A user's confirmation of a model's data-handling notice (GET/POST /users/me/settings/model-notices).

The server records the time and the digest of the notice the catalog holds now,
so a reworded notice is asked again; only provider_review models are recorded.
Confirmations live on their own ``MODEL_NOTICES`` item, never on ``SETTINGS``,
which the turn path reads before every first token.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, patch

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

import apis.app_api.user_settings.routes as settings_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.model_notices import MAX_ACKNOWLEDGEMENTS, ModelNoticeRepository
from apis.shared.models.models import ManagedModel
from apis.shared.user_settings.repository import UserSettingsRepository

TABLE = "test-user-settings"
USER = User(user_id="u-1", email="u1@example.edu", name="U", roles=["default"])
FABLE = "global.anthropic.claude-fable-5-2"
FIND = "apis.shared.models.managed_models.find_managed_model_by_model_id"


def _row(model_id: str, **kw) -> ManagedModel:
    return ManagedModel(
        id=f"row-{model_id}", modelId=model_id, modelName=model_id, provider="bedrock",
        providerName="Anthropic", inputModalities=["TEXT"], outputModalities=["TEXT"],
        maxInputTokens=1_000_000, enabled=True, inputPricePerMillionTokens=8.0,
        outputPricePerMillionTokens=40.0, createdAt=datetime(2026, 11, 16),
        updatedAt=datetime(2026, 11, 16), **kw,
    )


@pytest.fixture()
def table(monkeypatch):
    for k, v in {
        "AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing",
        "DYNAMODB_USER_SETTINGS_TABLE_NAME": TABLE,
    }.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            BillingMode="PAY_PER_REQUEST",
        )
        yield boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE)


@pytest.fixture()
def repo(table) -> ModelNoticeRepository:
    return ModelNoticeRepository(table_name=TABLE)


@pytest.fixture()
def client(repo) -> TestClient:
    app = FastAPI()
    app.include_router(settings_routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: USER
    app.dependency_overrides[settings_routes.get_model_notice_repository] = lambda: repo
    app.dependency_overrides[settings_routes.get_user_settings_repository] = lambda: UserSettingsRepository(table_name=TABLE)
    return TestClient(app)


def _ack(client, row):
    with patch(FIND, new_callable=AsyncMock, return_value=row):
        return client.post("/users/me/settings/model-notices", json={"modelId": row.model_id if row else FABLE})


def test_records_the_digest_the_catalog_holds(client):
    row = _row(FABLE)
    resp = _ack(client, row)
    assert resp.status_code == 200, resp.text
    entry = resp.json()["acknowledgements"][FABLE]
    assert entry["noticeDigest"] == row.data_handling_notice_digest
    assert entry["acknowledgedAt"]
    assert client.get("/users/me/settings/model-notices").json()["acknowledgements"][FABLE] == entry


def test_a_reworded_notice_records_a_new_digest(client):
    first = _ack(client, _row(FABLE)).json()["acknowledgements"][FABLE]["noticeDigest"]
    second = _ack(client, _row(FABLE, dataHandlingNotice="New wording.")).json()
    assert second["acknowledgements"][FABLE]["noticeDigest"] != first


def test_stored_on_its_own_item_never_on_settings(client, table):
    _ack(client, _row(FABLE))
    assert table.get_item(Key={"PK": "USER#u-1", "SK": "SETTINGS"}).get("Item") is None
    item = table.get_item(Key={"PK": "USER#u-1", "SK": "MODEL_NOTICES"})["Item"]
    assert set(item["acknowledgements"]) == {FABLE}


def test_an_ordinary_settings_save_neither_reads_nor_drops_them(client):
    _ack(client, _row(FABLE))
    resp = client.put("/users/me/settings", json={"memoryMode": "read_only"})
    assert resp.status_code == 200, resp.text
    assert "modelNoticeAcknowledgements" not in resp.json()
    assert FABLE in client.get("/users/me/settings/model-notices").json()["acknowledgements"]


@pytest.mark.parametrize("row", [None, _row("us.anthropic.claude-opus-5-5")])
def test_a_model_without_a_notice_is_a_404(client, row):
    assert _ack(client, row).status_code == 404


def test_none_recorded_reads_empty(client):
    assert client.get("/users/me/settings/model-notices").json() == {"acknowledgements": {}}


@pytest.mark.asyncio
async def test_the_map_is_capped_oldest_first(repo, monkeypatch):
    stamps = iter(f"2026-12-13T00:{i:04d}Z" for i in range(4 * MAX_ACKNOWLEDGEMENTS))
    monkeypatch.setattr("apis.shared.model_notices.repository.utc_now_iso", lambda: next(stamps))
    for i in range(MAX_ACKNOWLEDGEMENTS + 1):
        stored = await repo.acknowledge("u-1", f"m-{i}", "d")
    assert len(stored) == MAX_ACKNOWLEDGEMENTS
    assert "m-0" not in stored and f"m-{MAX_ACKNOWLEDGEMENTS}" in stored
