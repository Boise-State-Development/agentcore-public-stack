"""The daily AWS lifecycle check (docs/specs/model-retirement.md §11)."""

import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.shared.models import lifecycle_watch as lw
from apis.shared.models.lifecycle_watch import LifecycleState, StoredFacts, WatchedModel
from apis.shared.models.models import ManagedModel

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
TS = int(NOW.timestamp())
TODAY = NOW.date()
SONNET_45 = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
BASE_45 = "anthropic.claude-sonnet-4-5-20250929-v1:0"
SUCCESSOR = "us.anthropic.claude-sonnet-5-6"
LEGACY_AWS = {
    "status": "LEGACY",
    "legacyTime": datetime(2026, 10, 8, tzinfo=timezone.utc),
    "publicExtendedAccessTime": datetime(2027, 1, 8, tzinfo=timezone.utc),
    "endOfLifeTime": datetime(2027, 4, 8, tzinfo=timezone.utc),
}
LEGACY_FACT = {
    "state": "legacy",
    "legacyOn": "2026-10-08",
    "extendedAccessOn": "2027-01-08",
    "endOfLifeOn": "2027-04-08",
}


def _row(model_id=SONNET_45, **kw) -> ManagedModel:
    return ManagedModel(
        id=f"uuid-{model_id}",
        modelId=model_id,
        modelName=kw.pop("name", "Claude Sonnet 4.5"),
        provider=kw.pop("provider", "bedrock"),
        providerName="Anthropic",
        inputModalities=["TEXT"],
        outputModalities=["TEXT"],
        maxInputTokens=200000,
        enabled=kw.pop("enabled", True),
        inputPricePerMillionTokens=1.0,
        outputPricePerMillionTokens=5.0,
        createdAt=NOW,
        updatedAt=NOW,
        **kw,
    )


def _watched(**kw) -> WatchedModel:
    row = _row(**kw)
    return WatchedModel(row.model_id, row.model_name, row.provider, row)


def _error(code: str, message: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "GetFoundationModel")


def _bedrock(listed=None, get=None) -> MagicMock:
    client = MagicMock()
    client.list_foundation_models.return_value = {
        "modelSummaries": [{"modelId": k, "modelLifecycle": v} for k, v in (listed or {}).items()]
    }
    client.get_foundation_model.side_effect = get
    return client


class TestWatchedModels:
    def test_code_model_ids_match_the_agents_constants(self):
        """apis.shared can't import agents/, so the two copied ids are held equal here."""
        from agents.main_agent.config import constants
        from apis.shared.kb_backend.provisioning import EMBEDDING_MODEL_ID

        ids = {model_id for model_id, _ in lw.CODE_MODELS}
        source = open(constants.__file__, encoding="utf-8").read()
        assert constants.Defaults.MODEL_ID in ids
        assert 'NOVA_SONIC_MODEL_ID = "amazon.nova-2-sonic-v1:0"' in source
        assert "amazon.nova-2-sonic-v1:0" in ids
        assert EMBEDDING_MODEL_ID in ids

    def test_retired_rows_drop_out_and_disabled_ones_stay(self):
        rows = [_row(status="retired", replacedBy=SUCCESSOR), _row("amazon.nova-2-sonic-v1:0", enabled=False)]
        ids = [m.model_id for m in lw.watched_models(rows)]
        assert SONNET_45 not in ids
        assert ids.count("amazon.nova-2-sonic-v1:0") == 1

    def test_a_code_model_with_no_row_is_named_for_its_jobs(self):
        by_id = {m.model_id: m for m in lw.watched_models([])}
        micro = by_id["us.amazon.nova-micro-v1:0"]
        assert micro.record is None
        assert micro.name == "Conversation titles default, Tool summaries default"

    @pytest.mark.parametrize(
        "model_id,base",
        [
            (SONNET_45, BASE_45),
            ("global.openai.gpt-6.2-sol", "openai.gpt-6.2-sol"),
            ("openai.gpt-5.4", "openai.gpt-5.4"),
            ("us-gov.anthropic.claude-x", "anthropic.claude-x"),
        ],
    )
    def test_base_id(self, model_id, base):
        assert lw.base_model_id(model_id) == base


class TestFetchFacts:
    def test_reads_the_dates_aws_publishes(self):
        assert lw.fetch_facts(_bedrock({BASE_45: LEGACY_AWS}), [_watched()], {}) == {BASE_45: LEGACY_FACT}

    def test_a_model_gone_from_the_list_is_end_of_life_and_keeps_its_dates(self):
        gone = _error(
            "ResourceNotFoundException",
            "This model version has reached the end of its life. Use an active model version instead.",
        )
        facts = lw.fetch_facts(_bedrock(get=gone), [_watched()], {BASE_45: LEGACY_FACT})
        assert facts[BASE_45] == {**LEGACY_FACT, "state": "end_of_life"}

    def test_a_model_aws_never_listed_is_untracked_not_active(self):
        unknown = _error("ValidationException", "The provided model identifier is invalid.")
        model = _watched(model_id="google.gemma-4-31b", provider="mantle")
        assert lw.fetch_facts(_bedrock(get=unknown), [model], {}) == {"google.gemma-4-31b": {"state": "untracked"}}

    def test_a_throttled_lookup_keeps_what_was_known(self):
        throttled = _error("ThrottlingException", "slow down")
        facts = lw.fetch_facts(_bedrock(get=throttled), [_watched()], {BASE_45: LEGACY_FACT})
        assert facts[BASE_45] == LEGACY_FACT

    def test_never_asks_aws_about_another_providers_model(self):
        client = _bedrock()
        facts = lw.fetch_facts(client, [_watched(model_id="gpt-6.1", provider="openai")], {})
        assert facts == {"gpt-6.1": {"state": "untracked"}}
        client.get_foundation_model.assert_not_called()


class TestNotices:
    def _one(self, today=TODAY, fact=LEGACY_FACT, **row):
        notices = lw.build_notices([_watched(**row)], {BASE_45: fact}, today)
        assert len(notices) == 1
        return notices[0]

    def test_active_and_untracked_models_have_none(self):
        for state in ("active", "untracked"):
            assert lw.build_notices([_watched()], {BASE_45: {"state": state}}, TODAY) == []
        assert lw.build_notices([_watched()], {}, TODAY) == []

    def test_an_unplanned_legacy_model_needs_an_admin(self):
        notice = self._one()
        assert notice.needs_action
        assert "April 8, 2027" in notice.message and "Mark it deprecated" in notice.message

    def test_a_planned_retirement_is_quiet_until_the_dates_get_close(self):
        plan = dict(status="deprecated", replacedBy=SUCCESSOR, retiresOn="2027-03-01")
        assert not self._one(today=date(2026, 12, 1), **plan).needs_action
        prices = self._one(today=date(2027, 1, 2), **plan)
        assert prices.needs_action and "prices may rise on January 8, 2027" in prices.message
        assert "may have risen" in self._one(today=date(2027, 1, 10), **plan).message
        assert not self._one(today=date(2027, 2, 15), **plan).needs_action
        assert self._one(today=date(2027, 3, 20), **plan).needs_action

    def test_a_cutover_on_or_after_awss_date_is_too_late(self):
        notice = self._one(
            today=date(2026, 12, 1), status="deprecated", replacedBy=SUCCESSOR, retiresOn="2027-04-08"
        )
        assert notice.needs_action and "Move it earlier" in notice.message

    def test_past_the_date_it_says_requests_fail(self):
        assert "requests to it fail" in self._one(today=date(2027, 4, 8)).message
        assert "requests to it fail" in self._one(fact={"state": "end_of_life"}).message

    def test_a_code_model_needs_a_code_change(self):
        model = WatchedModel("amazon.titan-embed-text-v2:0", "Knowledge base embeddings", "bedrock")
        notice = lw.build_notices([model], {model.model_id: LEGACY_FACT}, TODAY)[0]
        assert notice.needs_action and not notice.in_catalog
        assert "code change" in notice.message


class TestCheckOnce:
    @pytest.fixture(autouse=True)
    def _setup(self, managed_models_table, monkeypatch):
        self.table = boto3.resource("dynamodb", region_name="us-east-1").Table(managed_models_table.name)
        monkeypatch.setattr(lw, "_table", lambda: self.table)
        monkeypatch.setattr(lw, "CODE_MODELS", ())
        self.catalog = [_row()]
        monkeypatch.setattr(lw, "list_all_managed_models", AsyncMock(side_effect=lambda: list(self.catalog)))
        self.emitted = []
        monkeypatch.setattr(
            "apis.shared.observability.emf.emit_models_needing_retirement", self.emitted.append
        )
        self.client = _bedrock({BASE_45: LEGACY_AWS, "anthropic.claude-sonnet-5-6": {"status": "ACTIVE"}})

    async def _check(self, now=TS):
        return await lw.check_once(client_factory=lambda: self.client, now=now)

    @property
    def calls(self):
        return self.client.list_foundation_models.call_count

    @pytest.mark.asyncio
    async def test_asks_aws_once_a_day_and_sends_the_gauge_every_pass(self):
        await self._check()
        await self._check(TS + 3600)
        assert self.calls == 1
        assert self.emitted == [[SONNET_45], [SONNET_45]]
        await self._check(TS + lw.CHECK_EVERY_SECONDS)
        assert self.calls == 2

    @pytest.mark.asyncio
    async def test_retiring_the_model_clears_the_gauge_without_another_check(self):
        await self._check()
        self.catalog = [_row(status="retired", replacedBy=SUCCESSOR)]
        await self._check(TS + 3600)
        assert self.emitted[-1] == []
        assert self.calls == 1

    @pytest.mark.asyncio
    async def test_a_newly_added_model_does_not_wait_a_day(self):
        await self._check()
        self.catalog.append(_row(SUCCESSOR, name="Claude Sonnet 5.6"))
        await self._check(TS + 3600)
        assert self.calls == 2
        await self._check(TS + 7200)
        assert self.calls == 2

    @pytest.mark.asyncio
    async def test_another_tasks_claim_is_respected(self):
        assert lw._claim(self.table, TS)
        await self._check(TS + 1)
        assert self.calls == 0
        await self._check(TS + lw.CLAIM_SECONDS + 1)
        assert self.calls == 1

    @pytest.mark.asyncio
    async def test_a_failed_check_keeps_the_old_facts(self):
        await self._check()
        self.client.list_foundation_models.side_effect = _error("ThrottlingException", "slow down")
        with pytest.raises(ClientError):
            await self._check(TS + lw.CHECK_EVERY_SECONDS)
        stored = await lw.load_facts()
        assert stored.checked_at == TS and stored.facts == {BASE_45: LEGACY_FACT}

    @pytest.mark.asyncio
    async def test_the_item_never_appears_as_a_catalog_row(self):
        from apis.shared.models.managed_models import _scan_managed_model_items

        await self._check()
        with patch("apis.shared.models.managed_models.dynamodb", boto3.resource("dynamodb", region_name="us-east-1")):
            assert _scan_managed_model_items(self.table.name) == []


class TestLoop:
    @pytest.mark.asyncio
    async def test_a_no_op_without_the_table(self, monkeypatch):
        monkeypatch.delenv("DYNAMODB_MANAGED_MODELS_TABLE_NAME", raising=False)
        await lw.run_lifecycle_watch()  # returns instead of looping forever

    @pytest.mark.asyncio
    async def test_survives_a_failed_pass(self, monkeypatch):
        monkeypatch.setenv("DYNAMODB_MANAGED_MODELS_TABLE_NAME", "t")
        check = AsyncMock(side_effect=[RuntimeError("boom"), []])
        monkeypatch.setattr(lw, "check_once", check)

        async def _sleep(_):
            if check.await_count == 2:
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await lw.run_lifecycle_watch(sleep=_sleep)
        assert check.await_count == 2


class TestRoute:
    ROUTES = "apis.app_api.admin.model_lifecycle.routes"

    def _app(self) -> FastAPI:
        from apis.app_api.admin.routes import router

        app = FastAPI()
        app.include_router(router)
        return app

    def test_returns_notices_for_an_admin(self):
        from apis.shared.auth.models import User
        from tests.conftest import override_admin_auth

        app = self._app()
        override_admin_auth(app, lambda: User(email="a@example.com", user_id="a", name="A", roles=["Admin"]))
        stored = StoredFacts({BASE_45: LEGACY_FACT, "amazon.titan-embed-text-v2:0": {"state": "untracked"}}, TS)
        with patch(f"{self.ROUTES}.load_facts", AsyncMock(return_value=stored)), patch(
            f"{self.ROUTES}.list_all_managed_models", AsyncMock(return_value=[_row()])
        ):
            body = TestClient(app).get("/admin/model-lifecycle").json()
        assert body["checkedAt"].startswith("2026-12-30")
        assert [n["modelId"] for n in body["notices"]] == [SONNET_45]
        assert body["notices"][0]["state"] == LifecycleState.LEGACY.value
        assert body["notices"][0]["inCatalog"] and body["notices"][0]["endOfLifeOn"] == "2027-04-08"
        assert body["untracked"] == ["Knowledge base embeddings"]

    def test_refuses_an_anonymous_caller(self):
        assert TestClient(self._app()).get("/admin/model-lifecycle").status_code in (401, 403)


def test_the_gauge_record_matches_the_alarm(monkeypatch):
    from apis.shared.observability import emf

    logged = MagicMock()
    monkeypatch.setattr(emf, "_emf_logger", SimpleNamespace(info=logged))
    emf.emit_models_needing_retirement([SONNET_45])
    record = __import__("json").loads(logged.call_args.args[0])
    assert record["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "AgentCoreStack/ModelLifecycle"
    assert record["ModelsNeedingRetirement"] == 1 and record["modelIds"] == [SONNET_45]
