"""Compaction settings (docs/specs/compaction-threshold-settings.md §5: S1, S2, S5, S6, S8)."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError

from agents.main_agent.session.compaction_models import CompactionConfig
from agents.main_agent.session.compaction_policy import CompactionPolicy
from apis.shared.caching import config_cache
from apis.shared.compaction_settings import repository, resolve
from apis.shared.compaction_settings.long_context import passes_line
from apis.shared.compaction_settings.models import (
    LEVEL_ORDER,
    CompactionSettings,
    settings_problem,
)
from apis.shared.compaction_settings.repository import SettingsConflict, load_settings, save_settings
from apis.shared.compaction_settings.resolve import apply_level, effective_level, resolve_compaction_config
from apis.shared.feature_flags import compaction_settings_enabled
from apis.shared.models.models import ManagedModel

SOONER, STANDARD, LATER = LEVEL_ORDER
WINDOWS = [None, 100_000, 200_000, 256_000, 272_000, 500_000, 1_000_000]
PREFIX = "AGENTCORE_MEMORY_COMPACTION_"
ENVIRONMENTS = [
    {},
    {"CEILING_CAP_TOKENS": "200000"},
    {"CEILING_CAP_TOKENS": "7300"},
    {"TOKEN_THRESHOLD": "50000", "PROTECTED_TURNS": "5"},
    {"HARD_CEILING_RATIO": "0.5"},
    {"MODEL_RELATIVE_ENABLED": "false"},
    {"ENABLED": "false"},
]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    monkeypatch.delenv("DYNAMODB_MANAGED_MODELS_TABLE_NAME", raising=False)
    config_cache.get_config_cache().clear()
    yield
    config_cache.get_config_cache().clear()


@pytest.fixture
def table(monkeypatch):
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        created = ddb.create_table(
            TableName="managed-models",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        monkeypatch.setenv("DYNAMODB_MANAGED_MODELS_TABLE_NAME", "managed-models")
        monkeypatch.setattr(repository, "_table", lambda name: created)
        yield created


def _base(monkeypatch, env=None) -> CompactionConfig:
    for name, value in (env or {}).items():
        monkeypatch.setenv(PREFIX + name, value)
    return CompactionConfig.from_env()


def _policy(base, level, window, settings=None):
    return CompactionPolicy.resolve(apply_level(base, settings, level), window)


@pytest.mark.parametrize("value,on", [(None, False), ("", False), ("false", False), ("1", False), (" TRUE ", True)])
def test_flag_is_opt_in(monkeypatch, value, on):
    monkeypatch.delenv("COMPACTION_SETTINGS_ENABLED")
    if value is not None:
        monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", value)
    assert compaction_settings_enabled() is on


class TestParity:
    """S1: with nothing set, nothing changes."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("env", ENVIRONMENTS)
    async def test_no_item_gives_todays_policy(self, monkeypatch, table, env):
        base = _base(monkeypatch, env)
        resolved = await resolve_compaction_config(base)
        assert resolved.config is base
        assert (resolved.level, resolved.level_source) == (STANDARD, "builtin")
        for window in WINDOWS:
            assert (
                CompactionPolicy.resolve(resolved.config, window).to_dict()
                == CompactionPolicy.resolve(base, window).to_dict()
            )

    @pytest.mark.asyncio
    async def test_flag_off_never_reads(self, monkeypatch):
        monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
        base = _base(monkeypatch)
        with patch.object(resolve, "load_settings", AsyncMock()) as load:
            assert (await resolve_compaction_config(base, user_level="later")).config is base
        load.assert_not_called()

    @pytest.mark.parametrize("env", [{"MODEL_RELATIVE_ENABLED": "false"}, {"ENABLED": "false"}])
    def test_legacy_mode_and_compaction_off_ignore_levels(self, monkeypatch, env):
        base = _base(monkeypatch, env)
        assert all(apply_level(base, None, level) is base for level in LEVEL_ORDER)


class TestLevels:
    def test_the_numbers_each_level_gives(self, monkeypatch):
        base = _base(monkeypatch)
        table = {
            window: [
                (p.ceiling, p.floor, p.hard_ceiling)
                for p in (_policy(base, level, window) for level in LEVEL_ORDER)
            ]
            for window in (100_000, 200_000, 1_000_000)
        }
        assert table == {
            100_000: [(40_000, 10_000, 60_000), (50_000, 12_500, 70_000), (60_000, 15_000, 70_000)],
            200_000: [(50_000, 12_500, 75_000), (100_000, 25_000, 140_000), (120_000, 30_000, 140_000)],
            1_000_000: [(50_000, 12_500, 75_000), (100_000, 25_000, 150_000), (200_000, 50_000, 300_000)],
        }

    def test_an_env_override_moves_standard_only(self, monkeypatch):
        """S2."""
        base = _base(monkeypatch, {"CEILING_CAP_TOKENS": "150000"})
        assert [_policy(base, level, 1_000_000).ceiling for level in LEVEL_ORDER] == [50_000, 150_000, 200_000]

    @pytest.mark.parametrize("cap", ["7300", "300000"])
    def test_an_extreme_standard_keeps_the_labels_true(self, monkeypatch, cap):
        base = _base(monkeypatch, {"CEILING_CAP_TOKENS": cap})
        ceilings = [_policy(base, level, 1_000_000).ceiling for level in LEVEL_ORDER]
        assert ceilings == sorted(ceilings)

    def test_unknown_window_can_be_lowered_but_never_raised(self, monkeypatch):
        base = _base(monkeypatch)
        assert [_policy(base, level, None).ceiling for level in LEVEL_ORDER] == [50_000, 100_000, 100_000]

    def test_base_is_never_mutated(self, monkeypatch):
        base, untouched = _base(monkeypatch), CompactionConfig.from_env()
        apply_level(base, CompactionSettings(shared={"protectedTurns": 7}), LATER)
        assert base == untouched


class TestEffectiveLevel:
    @pytest.mark.parametrize(
        "settings,user,expected",
        [
            (None, None, (STANDARD, "builtin")),
            (None, "later", (LATER, "user")),
            (CompactionSettings(defaultLevel="sooner"), None, (SOONER, "admin")),
            (CompactionSettings(defaultLevel="sooner"), "standard", (STANDARD, "user")),
            (CompactionSettings(allowedLevels=["sooner", "standard"]), "later", (STANDARD, "admin")),
            (CompactionSettings(userChoiceEnabled=False), "later", (STANDARD, "admin")),
            (CompactionSettings(), "whenever", (STANDARD, "admin")),
        ],
    )
    def test_precedence(self, settings, user, expected):
        assert effective_level(settings, user) == expected


class TestValidation:
    @pytest.mark.parametrize(
        "body,problem",
        [
            ({}, None),
            ({"defaultLevel": "later", "allowedLevels": ["standard"]}, "include the default"),
            ({"levels": {"sooner": {"ceilingCapTokens": 150_000}}}, "'sooner' must not trigger after 'standard'"),
            ({"levels": {"later": {"ceilingRatio": 0.3}}}, "'standard' must not trigger after 'later'"),
            ({"shared": {"hardCeilingRatio": 0.6}}, "below the hard ceiling"),
            ({"levels": {"standard": {"ceilingCapTokens": 250_000}}}, None),
            ({"levels": {"later": {"ceilingCapTokens": 300_000}}, "shared": {"floorRatio": 0.3}}, None),
        ],
    )
    def test_rules_across_fields(self, monkeypatch, body, problem):
        found = settings_problem(CompactionSettings(**body), _base(monkeypatch))
        assert found is None if problem is None else problem in found

    def test_a_plain_item_is_valid_under_any_environment(self, monkeypatch):
        base = _base(monkeypatch, {"HARD_CEILING_RATIO": "0.5"})
        assert settings_problem(CompactionSettings(defaultLevel="later"), base) is None

    @pytest.mark.parametrize(
        "body",
        [
            {"levels": {"later": {"ceilingRatio": 0.7}}},
            {"levels": {"sooner": {"ceilingCapTokens": 19_999}}},
            {"shared": {"protectedTurns": 0}},
            {"shared": {"hardCeilingMultiplier": 1.0}},
        ],
    )
    def test_field_ranges(self, body):
        with pytest.raises(ValidationError):
            CompactionSettings(**body)


class TestStoreAndResolve:
    @pytest.mark.asyncio
    async def test_round_trip(self, table):
        assert await load_settings() is None
        sent = CompactionSettings(
            defaultLevel="sooner",
            levels={"later": {"ceilingRatio": 0.55}, "sooner": {}},
            shared={"floorRatio": 0.3},
        )
        saved = await save_settings(sent, updated_by="admin@example.com")
        loaded = await load_settings()
        assert loaded.version == saved.version == 1
        assert loaded.default_level is SOONER
        assert loaded.overrides() == {"levels": {"later": {"ceilingRatio": 0.55}}, "shared": {"floorRatio": 0.3}}
        assert table.scan()["Items"][0]["PK"] == "SYSTEM#COMPACTION"

    @pytest.mark.asyncio
    async def test_a_stale_version_conflicts(self, table):
        await save_settings(CompactionSettings(), updated_by="a")
        for stale in (0, 2):
            with pytest.raises(SettingsConflict):
                await save_settings(CompactionSettings(version=stale), updated_by="b")
        assert (await save_settings(CompactionSettings(version=1), updated_by="b")).version == 2

    @pytest.mark.asyncio
    async def test_admin_and_user_levels_reach_the_config(self, monkeypatch, table):
        base = _base(monkeypatch)
        await save_settings(
            CompactionSettings(defaultLevel="sooner", shared={"protectedTurns": 5}), updated_by="a"
        )
        admin = await resolve_compaction_config(base)
        user = await resolve_compaction_config(base, user_level="later")
        assert (admin.level_source, admin.config.ceiling_cap_tokens, admin.config.protected_turns) == ("admin", 50_000, 5)
        assert (user.level_source, user.config.ceiling_cap_tokens, user.config.protected_turns) == ("user", 200_000, 5)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad",
        [
            {"defaultLevel": "whenever"},
            {"shared": {"protectedTurns": 99}},
            {"defaultLevel": "later", "allowedLevels": ["sooner"]},
        ],
    )
    async def test_a_bad_item_falls_back_to_the_deployment(self, monkeypatch, table, bad):
        """S5."""
        table.put_item(Item={"PK": "SYSTEM#COMPACTION", "SK": "SYSTEM#COMPACTION", "version": 1, **bad})
        base = _base(monkeypatch)
        resolved = await resolve_compaction_config(base, user_level="later")
        assert resolved.config is base and resolved.level_source == "builtin"

    @pytest.mark.asyncio
    async def test_a_failed_read_falls_back(self, monkeypatch):
        base = _base(monkeypatch)
        with patch.object(resolve, "load_settings", AsyncMock(side_effect=RuntimeError("down"))):
            assert (await resolve_compaction_config(base)).config is base


class TestLongContext:
    """S6: a raised level never crosses the dearer rate card, and ``standard`` never moves."""

    def _pair(self, monkeypatch, window, prefix=None, settings=None):
        base = _base(monkeypatch)
        config = apply_level(base, settings, LATER)
        standard = CompactionPolicy.resolve(base, window).over_fixed_prefix(prefix)
        later = CompactionPolicy.resolve(config, window).over_fixed_prefix(prefix)
        return standard, later, config

    def test_untouched_below_the_line(self, monkeypatch):
        for window, line in ((100_000, 100_000), (272_000, 272_000), (1_000_000, None)):
            standard, later, config = self._pair(monkeypatch, window)
            assert later.under_long_context(line, standard, config) is later
            assert later.ceiling > standard.ceiling

    def test_held_just_under_the_line(self, monkeypatch):
        standard, later, config = self._pair(monkeypatch, 1_000_000)
        held = later.under_long_context(272_000, standard, config)
        assert held.hard_ceiling == 271_999
        assert standard.ceiling < held.ceiling < later.ceiling
        assert held.floor < held.ceiling < held.hard_ceiling

    def test_standard_is_never_changed(self, monkeypatch):
        standard, _, config = self._pair(monkeypatch, 1_000_000)
        assert standard.under_long_context(100_000, standard, config) is standard

    def test_a_line_under_standard_gives_standard(self, monkeypatch):
        standard, later, config = self._pair(monkeypatch, 1_000_000)
        assert later.under_long_context(100_000, standard, config) == standard

    @pytest.mark.parametrize("prefix", [20_000, 60_000, 80_000, 120_000, 196_000, 240_000])
    def test_holds_after_a_large_fixed_prefix(self, monkeypatch, prefix):
        standard, later, config = self._pair(monkeypatch, 1_000_000, prefix)
        held = later.under_long_context(272_000, standard, config)
        assert held.hard_ceiling <= max(271_999, standard.hard_ceiling)
        assert held.ceiling >= standard.ceiling
        # A cut must still have room to pay off (``over_fixed_prefix``).
        assert held.ceiling >= prefix + 2 * held.floor


class TestRoutes:
    """S8, and the admin surface."""

    PLAIN = {"defaultLevel": "sooner", "userChoiceEnabled": True, "allowedLevels": ["later", "sooner"], "version": 0}

    @pytest.fixture
    def client(self, table):
        from apis.app_api.admin.routes import router
        from apis.shared.auth.models import User
        from tests.conftest import override_admin_auth

        now = datetime(2026, 12, 28, tzinfo=timezone.utc)

        def row(model_id, window, enabled=True, line=None, long_window=None):
            return ManagedModel(
                id=model_id, modelId=model_id, modelName=model_id, provider="bedrock", providerName="p",
                inputModalities=["TEXT"], outputModalities=["TEXT"], maxInputTokens=window, enabled=enabled,
                inputPricePerMillionTokens=1.0, outputPricePerMillionTokens=5.0,
                longContextThresholdTokens=line, longContextMaxInputTokens=long_window, createdAt=now, updatedAt=now,
            )

        rows = [row("wide", 1_000_000, line=272_000), row("haiku", 100_000, line=100_000, long_window=1_000_000), row("off", 200_000, False)]
        app = FastAPI()
        app.include_router(router)
        override_admin_auth(
            app, lambda: User(email="admin@example.com", user_id="admin-1", name="Admin", roles=["Admin"])
        )
        routes = "apis.app_api.admin.compaction.routes"
        with patch(f"{routes}.list_all_managed_models", AsyncMock(return_value=rows)), patch(
            f"{routes}.get_audit_service"
        ) as audit:
            self.audit = audit.return_value.record
            yield TestClient(app)

    def test_get_with_nothing_stored(self, client):
        body = client.get("/admin/compaction").json()
        assert body["settings"]["version"] == 0 and body["settings"]["defaultLevel"] == "standard"
        assert body["levelValues"]["standard"] == {"ceilingRatio": 0.5, "ceilingCapTokens": 100_000}
        assert body["levelsApply"] is True and body["problem"] is None
        haiku, wide = body["models"]
        assert (haiku["modelId"], wide["modelId"]) == ("haiku", "wide")
        assert haiku["levels"]["later"]["ceiling"] == 60_000
        assert haiku["levels"]["later"]["longContextCapped"] is False
        assert wide["levels"]["later"]["longContextCapped"] is True
        assert wide["levels"]["later"]["hardCeiling"] == 271_999

    def test_put_saves_and_audits(self, client):
        response = client.put("/admin/compaction", json=self.PLAIN)
        assert response.status_code == 200, response.text
        settings = response.json()["settings"]
        assert settings["version"] == 1 and settings["updatedBy"] == "admin@example.com"
        assert settings["allowedLevels"] == ["sooner", "later"]
        kwargs = self.audit.call_args.kwargs
        assert kwargs["action"] == "compaction_settings.updated"
        assert kwargs["before"] == {} and kwargs["after"]["defaultLevel"] == "sooner"

    def test_a_stale_put_is_409_and_writes_no_audit(self, client):
        client.put("/admin/compaction", json=self.PLAIN)
        self.audit.reset_mock()
        assert client.put("/admin/compaction", json=self.PLAIN).status_code == 409
        self.audit.assert_not_called()

    def test_invalid_settings(self, client):
        assert client.put("/admin/compaction", json={**self.PLAIN, "allowedLevels": ["later"]}).status_code == 400
        assert client.put("/admin/compaction", json={**self.PLAIN, "typo": 1}).status_code == 422

    def test_reset_drops_only_the_numbers(self, client):
        client.put("/admin/compaction", json={**self.PLAIN, "shared": {"protectedTurns": 6}})
        body = client.delete("/admin/compaction/overrides?version=1").json()
        assert body["settings"]["defaultLevel"] == "sooner" and body["settings"]["version"] == 2
        assert body["sharedValues"]["protectedTurns"] == 3

    def test_the_long_context_switch_is_off_until_set_and_a_page_without_it_leaves_it(self, client):
        body = client.get("/admin/compaction").json()
        assert body["settings"]["longContext"] == {"userOptInEnabled": False, "ceilingCapTokens": None}
        assert body["longContextCapTokens"] == 300_000
        haiku, wide = body["models"]
        assert haiku["longContext"] == {
            "contextWindow": 1_000_000, "ceiling": 300_000, "floor": 75_000, "hardCeiling": 450_000, "passesLine": True,
        }
        assert wide["longContext"] is None

        choice = {"userOptInEnabled": True, "ceilingCapTokens": 100_000}
        body = client.put("/admin/compaction", json={**self.PLAIN, "longContext": choice}).json()
        assert body["settings"]["longContext"] == choice and body["longContextCapTokens"] == 100_000
        assert body["models"][0]["longContext"]["passesLine"] is False
        assert self.audit.call_args.kwargs["after"]["longContext"] == choice

        kept = client.put("/admin/compaction", json={**self.PLAIN, "version": 1}).json()
        assert kept["settings"]["longContext"] == choice
        reset = client.delete("/admin/compaction/overrides?version=2").json()
        assert reset["settings"]["longContext"] == choice
        for bad in (99_999, 500_001):
            wrong = {**self.PLAIN, "version": 3, "longContext": {"ceilingCapTokens": bad}}
            assert client.put("/admin/compaction", json=wrong).status_code == 422

    def test_an_unparsable_item_can_be_seen_and_repaired(self, client, table):
        table.put_item(
            Item={"PK": "SYSTEM#COMPACTION", "SK": "SYSTEM#COMPACTION", "version": 4, "defaultLevel": "whenever"}
        )
        body = client.get("/admin/compaction").json()
        assert body["problem"] and body["settings"]["version"] == 4
        assert client.put("/admin/compaction", json={**self.PLAIN, "version": 4}).status_code == 200

    def test_404_while_off_but_only_after_auth(self, client, monkeypatch):
        monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
        assert client.get("/admin/compaction").status_code == 404
        assert client.put("/admin/compaction", json=self.PLAIN).status_code == 404
        assert client.delete("/admin/compaction/overrides?version=1").status_code == 404
        client.app.dependency_overrides.clear()
        assert client.get("/admin/compaction").status_code == 401


class TestLongContext:
    """S9 and the numbers of S10 (§3.11)."""

    HAIKU = (100_000, 100_000)
    OPENAI = (272_000, 272_000)

    @staticmethod
    def _allowing(level="standard", **extra):
        return CompactionSettings(defaultLevel=level, version=1, longContext={"userOptInEnabled": True, **extra})

    @pytest.mark.asyncio
    @pytest.mark.parametrize("window,line", [HAIKU, OPENAI])
    @pytest.mark.parametrize("level", ["sooner", "standard", "later"])
    async def test_allowing_it_changes_no_level(self, monkeypatch, window, line, level):
        """S9: the levels read `maxInputTokens` alone, and the admin's switch moves none of them."""
        base = _base(monkeypatch)
        policies = []
        for item in (CompactionSettings(defaultLevel=level, version=1), self._allowing(level)):
            monkeypatch.setattr(resolve, "load_settings", AsyncMock(return_value=item))
            got = await resolve_compaction_config(base)
            policies.append(CompactionPolicy.for_turn(got.config, got.standard, window, long_context_threshold=line))
        assert policies[0] == policies[1]
        assert policies[0].hard_ceiling < line or level != "later"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("level", ["sooner", "standard", "later"])
    async def test_an_opted_in_conversation_gets_its_own_trigger(self, monkeypatch, level):
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(return_value=self._allowing(level)))
        got = await resolve_compaction_config(_base(monkeypatch))
        policy = CompactionPolicy.for_turn(got.long_context, got.long_context, 1_000_000)
        assert (policy.ceiling, policy.floor, policy.hard_ceiling) == (300_000, 75_000, 450_000)
        assert passes_line(got.long_context, 1_000_000, 100_000) and passes_line(got.long_context, 1_000_000, 272_000)

    @pytest.mark.asyncio
    async def test_a_low_admin_cap_leaves_a_line_out_of_reach(self, monkeypatch):
        item = self._allowing(ceilingCapTokens=200_000)
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(return_value=item))
        config = (await resolve_compaction_config(_base(monkeypatch))).long_context
        assert passes_line(config, 1_000_000, 100_000) and not passes_line(config, 1_000_000, 272_000)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("item", [None, CompactionSettings(version=1)])
    async def test_it_is_off_until_the_admin_allows_it(self, monkeypatch, item):
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(return_value=item))
        assert (await resolve_compaction_config(_base(monkeypatch))).long_context is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("env", [{"MODEL_RELATIVE_ENABLED": "false"}, {"ENABLED": "false"}])
    async def test_no_opt_in_where_levels_have_no_effect(self, monkeypatch, env):
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(return_value=self._allowing()))
        assert (await resolve_compaction_config(_base(monkeypatch, env))).long_context is None

    @pytest.mark.asyncio
    async def test_an_unread_item_is_told_apart_from_an_invalid_one(self, monkeypatch):
        base = _base(monkeypatch)
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(side_effect=RuntimeError("down")))
        assert (await resolve_compaction_config(base)).settings_read is False
        monkeypatch.setattr(resolve, "load_settings", AsyncMock(side_effect=ValueError("bad item")))
        assert (await resolve_compaction_config(base)).settings_read is True

    @pytest.mark.asyncio
    async def test_the_choice_round_trips(self, table):
        await save_settings(self._allowing(ceilingCapTokens=400_000).model_copy(update={"version": 0}), updated_by="a")
        stored = (await load_settings(fresh=True)).long_context
        assert (stored.user_opt_in_enabled, stored.ceiling_cap_tokens) == (True, 400_000)
