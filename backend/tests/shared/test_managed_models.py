"""Task 9: Managed models CRUD tests (moto DynamoDB)."""

import boto3
import pytest


def _make_model_data(model_id="claude-3", **kw):
    from apis.shared.models.models import ManagedModelCreate
    defaults = dict(
        modelId=model_id, modelName="Claude 3", provider="bedrock",
        providerName="Amazon Bedrock", inputModalities=["text"],
        outputModalities=["text"], maxInputTokens=100000, maxOutputTokens=4096,
        inputPricePerMillionTokens=3.0, outputPricePerMillionTokens=15.0,
    )
    defaults.update(kw)
    return ManagedModelCreate(**defaults)


class TestManagedModels:
    @pytest.fixture(autouse=True)
    def _patch_dynamodb(self, managed_models_table, monkeypatch):
        """Re-create the module-level dynamodb resource inside the active mock_aws context."""
        import apis.shared.models.managed_models as mm
        monkeypatch.setattr(mm, "dynamodb", boto3.resource("dynamodb", region_name="us-east-1"))

    @pytest.mark.asyncio
    async def test_create_and_get(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        data = _make_model_data()
        model = await create_managed_model(data)
        assert model.model_id == "claude-3"
        result = await get_managed_model(model.id)
        assert result is not None
        assert result.model_name == "Claude 3"

    @pytest.mark.asyncio
    async def test_create_duplicate_raises(self):
        from apis.shared.models.managed_models import create_managed_model
        await create_managed_model(_make_model_data())
        with pytest.raises(Exception):
            await create_managed_model(_make_model_data())

    @pytest.mark.asyncio
    async def test_list_all(self):
        from apis.shared.models.managed_models import create_managed_model, list_all_managed_models
        await create_managed_model(_make_model_data("m1"))
        await create_managed_model(_make_model_data("m2"))
        models = await list_all_managed_models()
        assert len(models) == 2

    @pytest.mark.asyncio
    async def test_update(self):
        from apis.shared.models.managed_models import create_managed_model, update_managed_model
        from apis.shared.models.models import ManagedModelUpdate
        model = await create_managed_model(_make_model_data())
        updates = ManagedModelUpdate(modelName="Claude 3.5")
        updated = await update_managed_model(model.id, updates)
        assert updated is not None
        assert updated.model_name == "Claude 3.5"

    @pytest.mark.asyncio
    async def test_delete(self):
        from apis.shared.models.managed_models import create_managed_model, delete_managed_model, get_managed_model
        model = await create_managed_model(_make_model_data())
        deleted = await delete_managed_model(model.id)
        assert deleted is True
        assert await get_managed_model(model.id) is None

    @pytest.mark.asyncio
    async def test_delete_nonexistent(self):
        from apis.shared.models.managed_models import delete_managed_model
        assert await delete_managed_model("nope") is False

    @pytest.mark.asyncio
    async def test_default_model_switching(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        m1 = await create_managed_model(_make_model_data("m1", isDefault=True))
        assert m1.is_default is True
        m2 = await create_managed_model(_make_model_data("m2", isDefault=True))
        assert m2.is_default is True
        m1_refreshed = await get_managed_model(m1.id)
        assert m1_refreshed.is_default is False

    @pytest.mark.asyncio
    async def test_supports_caching_default_bedrock(self):
        from apis.shared.models.managed_models import create_managed_model
        model = await create_managed_model(_make_model_data(provider="bedrock"))
        assert model.supports_caching is True

    @pytest.mark.asyncio
    async def test_supports_caching_default_openai(self):
        from apis.shared.models.managed_models import create_managed_model
        model = await create_managed_model(_make_model_data("gpt4", provider="openai"))
        assert model.supports_caching is False

    @pytest.mark.asyncio
    async def test_mantle_api_mode_defaults_to_chat(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        model = await create_managed_model(
            _make_model_data("qwen.qwen3-32b", provider="mantle", providerName="Qwen")
        )
        assert model.mantle_api_mode == "chat"
        assert model.mantle_region is None
        # Persists and reloads.
        reloaded = await get_managed_model(model.id)
        assert reloaded.mantle_api_mode == "chat"

    @pytest.mark.asyncio
    async def test_mantle_api_mode_explicit_responses_with_region(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        model = await create_managed_model(
            _make_model_data(
                "openai.gpt-5.4",
                provider="mantle",
                providerName="OpenAI",
                apiMode="responses",
                region="us-east-1",
            )
        )
        assert model.mantle_api_mode == "responses"
        assert model.mantle_region == "us-east-1"
        reloaded = await get_managed_model(model.id)
        assert reloaded.mantle_api_mode == "responses"
        assert reloaded.mantle_region == "us-east-1"

    @pytest.mark.asyncio
    async def test_mantle_fields_none_for_non_mantle(self):
        from apis.shared.models.managed_models import create_managed_model
        # Even if supplied, Mantle fields are inert for non-Mantle providers.
        model = await create_managed_model(
            _make_model_data(
                "claude-3", provider="bedrock", apiMode="responses", region="us-east-1"
            )
        )
        assert model.mantle_api_mode is None
        assert model.mantle_region is None


class TestReorderManagedModels:
    """The admin's drag order is the order every catalog reader sees."""

    @pytest.fixture(autouse=True)
    def _patch_dynamodb(self, managed_models_table, monkeypatch):
        import apis.shared.models.managed_models as mm
        monkeypatch.setattr(mm, "dynamodb", boto3.resource("dynamodb", region_name="us-east-1"))

    async def _create(self, *model_ids):
        from apis.shared.models.managed_models import create_managed_model
        return [await create_managed_model(_make_model_data(mid)) for mid in model_ids]

    @pytest.mark.asyncio
    async def test_unordered_catalog_lists_newest_first(self):
        from apis.shared.models.managed_models import list_all_managed_models
        await self._create("m1", "m2", "m3")
        listed = [m.model_id for m in await list_all_managed_models()]
        assert listed == ["m3", "m2", "m1"]

    @pytest.mark.asyncio
    async def test_reorder_persists_and_lists_in_that_order(self):
        from apis.shared.models.managed_models import (
            list_all_managed_models,
            reorder_managed_models,
        )
        m1, m2, m3 = await self._create("m1", "m2", "m3")

        returned = await reorder_managed_models([m2.id, m1.id, m3.id])

        assert [m.model_id for m in returned] == ["m2", "m1", "m3"]
        assert [m.sort_order for m in returned] == [0, 1, 2]
        # A fresh read, not just the return value: the cache was invalidated.
        assert [m.model_id for m in await list_all_managed_models()] == ["m2", "m1", "m3"]

    @pytest.mark.asyncio
    async def test_model_added_after_reorder_sorts_last(self):
        from apis.shared.models.managed_models import (
            list_all_managed_models,
            reorder_managed_models,
        )
        m1, m2 = await self._create("m1", "m2")
        await reorder_managed_models([m1.id, m2.id])
        await self._create("m3")

        listed = [m.model_id for m in await list_all_managed_models()]
        assert listed == ["m1", "m2", "m3"]

    @pytest.mark.asyncio
    async def test_order_missing_a_model_is_rejected(self):
        from apis.shared.models.managed_models import reorder_managed_models
        m1, m2, _ = await self._create("m1", "m2", "m3")
        with pytest.raises(ValueError, match="current catalog"):
            await reorder_managed_models([m1.id, m2.id])

    @pytest.mark.asyncio
    async def test_order_with_unknown_id_is_rejected(self):
        from apis.shared.models.managed_models import reorder_managed_models
        m1, = await self._create("m1")
        with pytest.raises(ValueError, match="current catalog"):
            await reorder_managed_models([m1.id, "nope"])

    @pytest.mark.asyncio
    async def test_duplicate_id_is_rejected(self):
        from apis.shared.models.managed_models import reorder_managed_models
        m1, m2 = await self._create("m1", "m2")
        with pytest.raises(ValueError, match="more than once"):
            await reorder_managed_models([m1.id, m1.id, m2.id])

    @pytest.mark.asyncio
    async def test_update_does_not_disturb_sort_order(self):
        from apis.shared.models.managed_models import (
            list_all_managed_models,
            reorder_managed_models,
            update_managed_model,
        )
        from apis.shared.models.models import ManagedModelUpdate
        m1, m2 = await self._create("m1", "m2")
        await reorder_managed_models([m1.id, m2.id])

        updated = await update_managed_model(m2.id, ManagedModelUpdate(modelName="Renamed"))

        assert updated.sort_order == 1
        assert [m.model_id for m in await list_all_managed_models()] == ["m1", "m2"]


class TestMaxTokensCeiling:
    """max_tokens spec must not exceed the model's declared output ceiling."""

    def test_default_above_ceiling_rejected(self):
        # Default 8192 is within the (absent) row bounds but exceeds the
        # model's 4096 ceiling — only the cross-field rule should fire.
        with pytest.raises(Exception):
            _make_model_data(
                maxOutputTokens=4096,
                supportedParams={"params": {"max_tokens": {"supported": True, "default": 8192}}},
            )

    def test_max_above_ceiling_rejected(self):
        with pytest.raises(Exception):
            _make_model_data(
                maxOutputTokens=4096,
                supportedParams={"params": {"max_tokens": {"supported": True, "max": 8192}}},
            )

    def test_within_ceiling_ok(self):
        m = _make_model_data(
            maxOutputTokens=8192,
            supportedParams={"params": {"max_tokens": {"supported": True, "max": 8192, "default": 8192}}},
        )
        assert m.max_output_tokens == 8192

    def test_unsupported_row_not_ceiling_checked(self):
        m = _make_model_data(
            maxOutputTokens=4096,
            supportedParams={"params": {"max_tokens": {"supported": False, "max": 999999, "default": 999999}}},
        )
        assert m.max_output_tokens == 4096

    def test_update_payload_enforced(self):
        from apis.shared.models.models import ManagedModelUpdate
        with pytest.raises(Exception):
            ManagedModelUpdate(
                maxOutputTokens=4096,
                supportedParams={"params": {"max_tokens": {"supported": True, "default": 8192}}},
            )


class TestEffortAllowed:
    """Enum params carry an `allowed` set; `default` must be a member.

    This is the per-model representation of the effort-tier difference
    (Sonnet 4.6 vs Opus 4.7) — data, not model-family branching in code.
    """

    def test_default_in_allowed_ok(self):
        m = _make_model_data(
            supportedParams={"params": {"effort": {
                "supported": True, "allowed": ["low", "medium", "high"], "default": "high",
            }}},
        )
        spec = m.supported_params.params["effort"]
        assert spec.allowed == ["low", "medium", "high"]
        assert spec.default == "high"

    def test_default_not_in_allowed_rejected(self):
        with pytest.raises(Exception):
            _make_model_data(
                supportedParams={"params": {"effort": {
                    "supported": True, "allowed": ["low", "medium", "high"], "default": "xhigh",
                }}},
            )

    def test_empty_allowed_rejected(self):
        with pytest.raises(Exception):
            _make_model_data(
                supportedParams={"params": {"effort": {
                    "supported": True, "allowed": [], "default": None,
                }}},
            )

    def test_allowed_without_default_ok(self):
        # No default is valid — runtime sends nothing, model uses its own
        # API default (effort "high").
        m = _make_model_data(
            supportedParams={"params": {"effort": {
                "supported": True, "allowed": ["low", "medium", "high", "xhigh", "max"],
            }}},
        )
        assert m.supported_params.params["effort"].default is None


class TestDefaultManagedModel:
    """``get_default_managed_model`` — the server-side fallback's source of truth."""

    @pytest.fixture(autouse=True)
    def _patch_dynamodb(self, managed_models_table, monkeypatch):
        import apis.shared.models.managed_models as mm
        monkeypatch.setattr(mm, "dynamodb", boto3.resource("dynamodb", region_name="us-east-1"))

    @pytest.mark.asyncio
    async def test_returns_the_flagged_row(self):
        from apis.shared.models.managed_models import create_managed_model, get_default_managed_model
        await create_managed_model(_make_model_data("m1"))
        await create_managed_model(_make_model_data("global.m2", isDefault=True, provider="bedrock-responses"))
        default = await get_default_managed_model()
        assert default is not None
        assert (default.model_id, default.provider) == ("global.m2", "bedrock-responses")

    @pytest.mark.asyncio
    async def test_none_when_no_row_is_flagged(self):
        from apis.shared.models.managed_models import create_managed_model, get_default_managed_model
        await create_managed_model(_make_model_data("m1"))
        assert await get_default_managed_model() is None

    @pytest.mark.asyncio
    async def test_a_disabled_default_does_not_count(self):
        # A turn must never land on a model the admin switched off.
        from apis.shared.models.managed_models import create_managed_model, get_default_managed_model
        await create_managed_model(_make_model_data("m1", isDefault=True, enabled=False))
        assert await get_default_managed_model() is None

    @pytest.mark.asyncio
    async def test_a_catalog_read_failure_is_a_fallback_not_an_error(self, monkeypatch):
        import apis.shared.models.managed_models as mm

        async def boom():
            raise RuntimeError("DynamoDB unavailable")

        monkeypatch.setattr(mm, "list_all_managed_models", boom)
        assert await mm.get_default_managed_model() is None


@pytest.mark.asyncio
async def test_a_retired_default_does_not_count(monkeypatch):
    # validate_lifecycle refuses this state at write time; the fallback must not
    # hand a turn to a model the runtime would then deny.
    import apis.shared.models.managed_models as mm
    from types import SimpleNamespace
    from apis.shared.models.models import ModelStatus

    retired = SimpleNamespace(model_id="m-old", is_default=True, enabled=True, status=ModelStatus.RETIRED)

    async def catalog():
        return [retired]

    monkeypatch.setattr(mm, "list_all_managed_models", catalog)
    assert await mm.get_default_managed_model() is None


class TestSpeechPricing:
    """Speech-to-speech rows carry a second rate card; text rows carry none."""

    @pytest.fixture(autouse=True)
    def _patch_dynamodb(self, managed_models_table, monkeypatch):
        import apis.shared.models.managed_models as mm
        monkeypatch.setattr(mm, "dynamodb", boto3.resource("dynamodb", region_name="us-east-1"))

    @pytest.mark.asyncio
    async def test_speech_rates_round_trip(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        data = _make_model_data(
            "amazon.nova-2-sonic-v1:0",
            inputModalities=["speech", "text"], outputModalities=["speech", "text"],
            inputPricePerMillionTokens=0.319, outputPricePerMillionTokens=2.651,
            speechInputPricePerMillionTokens=3.0, speechOutputPricePerMillionTokens=12.0,
        )
        created = await create_managed_model(data)
        stored = await get_managed_model(created.id)
        assert stored.speech_input_price_per_million_tokens == pytest.approx(3.0)
        assert stored.speech_output_price_per_million_tokens == pytest.approx(12.0)

    @pytest.mark.asyncio
    async def test_text_rows_store_no_speech_rates(self):
        from apis.shared.models.managed_models import create_managed_model, get_managed_model
        created = await create_managed_model(_make_model_data("text-only"))
        stored = await get_managed_model(created.id)
        assert stored.speech_input_price_per_million_tokens is None
        assert stored.speech_output_price_per_million_tokens is None

    @pytest.mark.asyncio
    async def test_speech_rates_reach_the_pricing_dict(self):
        from apis.shared.models.managed_models import create_managed_model
        from apis.shared.costs.pricing_config import get_model_pricing
        await create_managed_model(_make_model_data(
            "amazon.nova-2-sonic-v1:0",
            inputPricePerMillionTokens=0.319, outputPricePerMillionTokens=2.651,
            speechInputPricePerMillionTokens=3.0, speechOutputPricePerMillionTokens=12.0,
        ))
        pricing = await get_model_pricing("amazon.nova-2-sonic-v1:0")
        assert pricing["speechInputPricePerMtok"] == pytest.approx(3.0)
        assert pricing["speechOutputPricePerMtok"] == pytest.approx(12.0)
        assert pricing["inputPricePerMtok"] == pytest.approx(0.319)

    @pytest.mark.asyncio
    async def test_update_can_add_speech_rates_later(self):
        from apis.shared.models.managed_models import create_managed_model, update_managed_model
        from apis.shared.models.models import ManagedModelUpdate
        created = await create_managed_model(_make_model_data("sonic"))
        updated = await update_managed_model(
            created.id,
            ManagedModelUpdate(speechInputPricePerMillionTokens=3.0, speechOutputPricePerMillionTokens=12.0),
        )
        assert updated.speech_input_price_per_million_tokens == pytest.approx(3.0)
        assert updated.speech_output_price_per_million_tokens == pytest.approx(12.0)

    @pytest.mark.asyncio
    async def test_the_long_context_window_is_checked_against_the_row_and_can_be_cleared(self):
        from apis.shared.models.long_context import long_context_window
        from apis.shared.models.managed_models import create_managed_model, get_managed_model, update_managed_model
        from apis.shared.models.models import ManagedModelUpdate

        priced = dict(maxInputTokens=100_000, longContextThresholdTokens=100_000)
        with pytest.raises(ValueError, match="needs a long-context threshold"):
            await create_managed_model(_make_model_data(maxInputTokens=100_000, longContextMaxInputTokens=1_000_000))
        with pytest.raises(ValueError, match="must be above both"):
            await create_managed_model(_make_model_data(**priced, longContextMaxInputTokens=100_000))

        model = await create_managed_model(_make_model_data(**priced, longContextMaxInputTokens=1_000_000))
        assert long_context_window(await get_managed_model(model.id)) == 1_000_000
        # An update names one field; the rule still sees the whole row.
        with pytest.raises(ValueError, match="must be above both"):
            await update_managed_model(model.id, ManagedModelUpdate(maxInputTokens=1_000_000))
        await update_managed_model(model.id, ManagedModelUpdate(modelName="Renamed"))
        assert (await get_managed_model(model.id)).long_context_max_input_tokens == 1_000_000
        await update_managed_model(model.id, ManagedModelUpdate(longContextMaxInputTokens=0))
        assert (await get_managed_model(model.id)).long_context_max_input_tokens is None
