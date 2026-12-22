"""Unit tests for provider-aware token-usage normalization.

The invariant under test is the one ``CostCalculator`` and the context-size
sum in the stream coordinator both depend on: ``inputTokens``,
``cacheReadInputTokens`` and ``cacheWriteInputTokens`` are **disjoint**, and
their sum is the call's total input.

Bedrock Converse already satisfies it. The OpenAI family does not — per AWS's
GPT-5.6 prompt-caching guidance ``input_tokens = cached_tokens +
cache_write_tokens + non-cached remainder`` — so its usage is rewritten at the
model seam.

The SDK-shape tests below deliberately drive the *real* ``strands`` model
classes with *real* ``openai`` usage objects rather than hand-rolled stubs. A
stub that merely matches the broken behavior would hide the bug, and the whole
mapping hangs off two SDK details (the chunk-formatter method name, and
whether Strands' ``inputTokens`` still includes the cache buckets) that a
version bump can move.
"""

import pytest

from apis.shared.models.usage_normalization import (
    UsageProvider,
    normalize_usage,
    usage_normalized,
)


# Wire-shaped usage payloads, as the provider returns them.
#
# GPT-5.6 Responses: a 30k stable prefix served from cache, a 400-token
# increment written to cache, ~100 tokens of genuinely new input.
OPENAI_RESPONSES_WIRE_USAGE = {
    "input_tokens": 30_500,
    "input_tokens_details": {"cached_tokens": 30_000, "cache_write_tokens": 400},
    "output_tokens": 120,
    "output_tokens_details": {"reasoning_tokens": 64},
    "total_tokens": 30_620,
}

# GPT-5.4 Chat Completions: implicit caching only, no write bucket exists.
OPENAI_CHAT_WIRE_USAGE = {
    "prompt_tokens": 5_000,
    "completion_tokens": 50,
    "total_tokens": 5_050,
    "prompt_tokens_details": {"cached_tokens": 4_096},
}


# Gemini 2.5 implicit caching: a 5k prompt, 4k of it served from cache. Gemini
# reports no cache-write bucket.
GEMINI_WIRE_USAGE = {
    "prompt_token_count": 5_000,
    "cached_content_token_count": 4_000,
    "candidates_token_count": 10,
    "total_token_count": 5_010,
}


def _gemini_usage_chunk(model):
    from google.genai import types

    usage_obj = types.GenerateContentResponseUsageMetadata(**GEMINI_WIRE_USAGE)
    return model._format_chunk({"chunk_type": "metadata", "data": usage_obj})["metadata"]["usage"]


def _assert_disjoint(usage: dict) -> None:
    """Assert the three input buckets partition the call's total input."""
    total_input = (
        (usage.get("inputTokens") or 0)
        + (usage.get("cacheReadInputTokens") or 0)
        + (usage.get("cacheWriteInputTokens") or 0)
    )
    assert total_input == (usage["totalTokens"] - usage["outputTokens"]), (
        "input buckets must partition total input; overlapping buckets are "
        "double-billed by CostCalculator"
    )


class TestNormalizeUsageDisjointInvariant:
    """The per-provider contract: what gets rewritten and what must not."""

    def test_bedrock_usage_is_already_disjoint_and_untouched(self):
        # Converse reports the three buckets pre-partitioned.
        usage = {
            "inputTokens": 100,
            "outputTokens": 120,
            "totalTokens": 30_620,
            "cacheReadInputTokens": 30_000,
            "cacheWriteInputTokens": 400,
        }
        _assert_disjoint(usage)

        normalized = normalize_usage(usage, UsageProvider.BEDROCK)

        assert normalized == usage
        _assert_disjoint(normalized)

    def test_openai_usage_is_normalized_to_disjoint(self):
        # What Strands hands us for GPT-5.6 once cache_write_tokens is mapped:
        # inputTokens is the *inclusive* total.
        usage = {
            "inputTokens": 30_500,
            "outputTokens": 120,
            "totalTokens": 30_620,
            "cacheReadInputTokens": 30_000,
            "cacheWriteInputTokens": 400,
        }
        with pytest.raises(AssertionError):
            _assert_disjoint(usage)

        normalized = normalize_usage(usage, UsageProvider.OPENAI)

        assert normalized["inputTokens"] == 100
        assert normalized["cacheReadInputTokens"] == 30_000
        assert normalized["cacheWriteInputTokens"] == 400
        _assert_disjoint(normalized)

    def test_openai_read_only_call_subtracts_only_the_read_bucket(self):
        usage = {
            "inputTokens": 5_000,
            "outputTokens": 50,
            "totalTokens": 5_050,
            "cacheReadInputTokens": 4_096,
        }
        normalized = normalize_usage(usage, UsageProvider.OPENAI)

        assert normalized["inputTokens"] == 904
        _assert_disjoint(normalized)

    def test_openai_uncached_call_is_unchanged(self):
        usage = {"inputTokens": 1_000, "outputTokens": 50, "totalTokens": 1_050}

        assert normalize_usage(usage, UsageProvider.OPENAI) == usage

    def test_negative_result_is_clamped_at_zero(self):
        # Guards against the upstream reporting bug where the cache buckets
        # summed to more than the inclusive total: a negative bucket would
        # credit dollars back against the bill.
        usage = {
            "inputTokens": 4_583,
            "outputTokens": 10,
            "totalTokens": 4_593,
            "cacheReadInputTokens": 3_945,
            "cacheWriteInputTokens": 4_580,
        }
        assert normalize_usage(usage, UsageProvider.OPENAI)["inputTokens"] == 0

    def test_none_valued_buckets_are_treated_as_zero(self):
        usage = {
            "inputTokens": None,
            "outputTokens": 10,
            "totalTokens": 10,
            "cacheReadInputTokens": None,
            "cacheWriteInputTokens": None,
        }
        assert normalize_usage(usage, UsageProvider.OPENAI) == usage

    def test_returns_a_copy_and_never_mutates_the_input(self):
        usage = {
            "inputTokens": 30_500,
            "outputTokens": 120,
            "totalTokens": 30_620,
            "cacheReadInputTokens": 30_000,
        }
        normalized = normalize_usage(usage, UsageProvider.OPENAI)

        assert normalized is not usage
        assert usage["inputTokens"] == 30_500


class TestStrandsSdkContract:
    """Pin the SDK facts the shim is built on.

    If a Strands bump breaks any of them, these fail loudly here rather than
    silently double-billing every OpenAI-family token in production.

    Since the local ``cache_write_tokens`` recovery was removed, the two
    ``surfaces_cache_writes`` tests below are the *only* thing standing between
    an upstream regression and a silently invisible 1.25x write premium. They
    drive the real SDK deliberately — do not restub them.
    """

    def test_chunk_formatter_seams_still_exist(self):
        from strands.models import OpenAIResponsesModel
        from strands.models.openai import OpenAIModel

        # The Responses model formats through a private seam, the Chat
        # Completions model through a public one. usage_normalized() picks
        # whichever exists; it raises TypeError if neither does.
        assert hasattr(OpenAIResponsesModel, "_format_chunk")
        assert hasattr(OpenAIModel, "format_chunk")

    def test_responses_sdk_surfaces_cache_writes_but_input_stays_inclusive(self):
        """The bug this module exists to fix, asserted against the real SDK.

        strands-agents 1.57.2 (#4193) maps Responses ``cache_write_tokens``,
        which is why we no longer recover it ourselves. ``inputTokens`` is
        still the inclusive total, so disjointness remains ours to restore —
        exactly once.
        """
        from openai.types.responses.response_usage import ResponseUsage
        from strands.models import OpenAIResponsesModel

        model = OpenAIResponsesModel(
            bedrock_mantle_config={"region": "us-west-2"},
            model_id="openai.gpt-5.6-sol",
        )
        usage_obj = ResponseUsage.model_validate(OPENAI_RESPONSES_WIRE_USAGE)

        raw = model._format_chunk({"chunk_type": "metadata", "data": usage_obj})
        usage = raw["metadata"]["usage"]

        # inputTokens is the inclusive total, not the uncached remainder...
        assert usage["inputTokens"] == 30_500
        assert usage["cacheReadInputTokens"] == 30_000
        # ...and the write bucket is reported, but still inside inputTokens.
        assert usage["cacheWriteInputTokens"] == 400

        with pytest.raises(AssertionError):
            _assert_disjoint(usage)

    def test_chat_completions_sdk_now_surfaces_cache_writes(self):
        """strands-agents 1.57 (#4361) maps Chat Completions cache writes.

        They arrive as ``cacheWriteInputTokens`` beside an ``inputTokens`` that
        is still inclusive, so the shim must subtract them exactly once — which
        is what ``normalize_usage`` already does for any write bucket present.
        """
        from openai.types.completion_usage import CompletionUsage
        from strands.models.openai import OpenAIModel

        wire = {
            "prompt_tokens": 10_000,
            "completion_tokens": 50,
            "total_tokens": 10_050,
            "prompt_tokens_details": {"cached_tokens": 6_000, "cache_write_tokens": 3_000},
        }
        usage_obj = CompletionUsage.model_validate(wire)

        raw = OpenAIModel(client_args={"api_key": "test-key"}, model_id="openai.gpt-5.6").format_chunk(
            {"chunk_type": "metadata", "data": usage_obj}
        )["metadata"]["usage"]
        assert raw["inputTokens"] == 10_000
        assert raw["cacheWriteInputTokens"] == 3_000

        normalized = usage_normalized(OpenAIModel)(
            client_args={"api_key": "test-key"}, model_id="openai.gpt-5.6"
        ).format_chunk({"chunk_type": "metadata", "data": usage_obj})["metadata"]["usage"]
        assert normalized["inputTokens"] == 1_000
        assert normalized["cacheReadInputTokens"] == 6_000
        assert normalized["cacheWriteInputTokens"] == 3_000
        _assert_disjoint(normalized)

    def test_gemini_sdk_reports_inclusive_input_beside_cache_reads(self):
        """Gemini's ``prompt_token_count`` includes the cached tokens (issue #642).

        Strands passes it straight through as ``inputTokens`` and also reports
        ``cacheReadInputTokens``, so the buckets overlap until normalized. If a
        Strands bump starts subtracting upstream, this fails and the wrapper
        in ``AgentFactory._create_gemini_model`` must come off with it, or the
        cache reads get subtracted twice.
        """
        from strands.models.gemini import GeminiModel

        assert hasattr(GeminiModel, "_format_chunk")
        usage = _gemini_usage_chunk(GeminiModel(client_args={"api_key": "test-key"}, model_id="gemini-2.5-flash"))

        assert usage["inputTokens"] == 5_000
        assert usage["cacheReadInputTokens"] == 4_000
        assert "cacheWriteInputTokens" not in usage
        with pytest.raises(AssertionError):
            _assert_disjoint(usage)

    def test_bedrock_usage_is_still_disjoint_upstream(self):
        """Tripwire for strands-agents/harness-sdk#4618.

        That proposal would make the Bedrock adapter fold cache tokens into
        ``inputTokens``, and delete the read-time ``_total_prompt_tokens`` sum
        that exists only because Bedrock reports disjoint buckets. When this
        helper disappears, ``normalize_usage``'s "leave Bedrock untouched"
        contract inverts and every cached Bedrock token is priced twice — the
        bump that removes it must carry the matching normalization change.
        """
        from strands.telemetry import metrics

        assert hasattr(metrics, "_total_prompt_tokens")
        usage = {"inputTokens": 100, "outputTokens": 1, "totalTokens": 30_501, "cacheReadInputTokens": 30_000,
                 "cacheWriteInputTokens": 400}
        assert metrics._total_prompt_tokens(usage) == 30_500

    def test_bedrock_model_passes_converse_usage_through_disjoint(self):
        """Tripwire for strands-agents/harness-sdk#4618, on the usage itself.

        The helper check above can pass while the convention flips: upstream
        has been asked to keep ``_total_prompt_tokens`` as a warning rather
        than delete it. This drives the real ``BedrockModel`` and ``Agent``
        over a stubbed Converse stream and asserts the usage that reaches us
        (the ``metadata`` event our stream processor prices, and the agent's
        accumulated metrics) still has ``inputTokens`` *excluding* the cache
        buckets. If it fails, Strands now folds cache tokens into
        ``inputTokens`` for Bedrock: ``normalize_usage`` must subtract them
        for Bedrock too before this bump can merge, or every cached token is
        priced twice.
        """
        from unittest.mock import MagicMock

        from strands import Agent
        from strands.models import BedrockModel

        wire_usage = {
            "inputTokens": 100,
            "outputTokens": 1,
            "totalTokens": 30_501,
            "cacheReadInputTokens": 30_000,
            "cacheWriteInputTokens": 400,
        }
        client = MagicMock()
        client.converse_stream.return_value = {
            "stream": iter(
                [
                    {"messageStart": {"role": "assistant"}},
                    {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}},
                    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Hi"}}},
                    {"contentBlockStop": {"contentBlockIndex": 0}},
                    {"messageStop": {"stopReason": "end_turn"}},
                    {"metadata": {"usage": dict(wire_usage), "metrics": {"latencyMs": 1}}},
                ]
            )
        }
        model = BedrockModel(model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0", region_name="us-west-2")
        model.client = client
        agent = Agent(model=model, callback_handler=None)

        seen: list[dict] = []

        async def run() -> None:
            async for event in agent.stream_async("hello"):
                raw = event.get("event") if isinstance(event, dict) else None
                if isinstance(raw, dict) and "metadata" in raw:
                    seen.append(dict(raw["metadata"]["usage"]))

        import asyncio

        asyncio.run(run())

        assert client.converse_stream.called, "the stub client was not reached"
        assert seen, "no metadata usage event surfaced from Agent.stream_async"
        for usage in [seen[-1], dict(agent.event_loop_metrics.accumulated_usage)]:
            assert usage["inputTokens"] == 100
            assert usage["cacheReadInputTokens"] == 30_000
            assert usage["cacheWriteInputTokens"] == 400
            _assert_disjoint(usage)

    def test_usage_normalized_raises_when_the_seam_disappears(self):
        class _Seamless:
            pass

        with pytest.raises(TypeError, match="chunk-formatting seam moved"):
            usage_normalized(_Seamless)


class TestUsageNormalizedModelClass:
    """End-to-end through the wrapped model classes."""

    def test_responses_model_emits_disjoint_usage_with_cache_writes(self):
        from openai.types.responses.response_usage import ResponseUsage
        from strands.models import OpenAIResponsesModel

        model = usage_normalized(OpenAIResponsesModel)(
            bedrock_mantle_config={"region": "us-west-2"},
            model_id="openai.gpt-5.6-sol",
        )
        usage_obj = ResponseUsage.model_validate(OPENAI_RESPONSES_WIRE_USAGE)

        chunk = model._format_chunk({"chunk_type": "metadata", "data": usage_obj})
        usage = chunk["metadata"]["usage"]

        assert usage["inputTokens"] == 100
        assert usage["cacheReadInputTokens"] == 30_000
        assert usage["cacheWriteInputTokens"] == 400
        _assert_disjoint(usage)

    def test_chat_completions_model_emits_disjoint_usage(self):
        from openai.types.completion_usage import CompletionUsage
        from strands.models.openai import OpenAIModel

        model = usage_normalized(OpenAIModel)(
            client_args={"api_key": "test-key"}, model_id="openai.gpt-5.4"
        )
        usage_obj = CompletionUsage.model_validate(OPENAI_CHAT_WIRE_USAGE)

        chunk = model.format_chunk({"chunk_type": "metadata", "data": usage_obj})
        usage = chunk["metadata"]["usage"]

        assert usage["inputTokens"] == 904
        assert usage["cacheReadInputTokens"] == 4_096
        # No write bucket exists on Chat Completions — don't invent one.
        assert "cacheWriteInputTokens" not in usage
        _assert_disjoint(usage)

    def test_gemini_model_emits_disjoint_usage(self):
        from strands.models.gemini import GeminiModel

        model = usage_normalized(GeminiModel)(client_args={"api_key": "test-key"}, model_id="gemini-2.5-flash")
        usage = _gemini_usage_chunk(model)

        assert usage["inputTokens"] == 1_000
        assert usage["cacheReadInputTokens"] == 4_000
        assert "cacheWriteInputTokens" not in usage
        _assert_disjoint(usage)

    def test_non_metadata_chunks_pass_through_untouched(self):
        from strands.models import OpenAIResponsesModel

        model = usage_normalized(OpenAIResponsesModel)(
            bedrock_mantle_config={"region": "us-west-2"},
            model_id="openai.gpt-5.6-sol",
        )
        chunk = model._format_chunk(
            {"chunk_type": "content_delta", "data_type": "text", "data": "hi"}
        )

        assert chunk == {"contentBlockDelta": {"delta": {"text": "hi"}}}

    def test_subclass_is_memoized_and_keeps_isinstance(self):
        from strands.models import OpenAIResponsesModel

        first = usage_normalized(OpenAIResponsesModel)
        second = usage_normalized(OpenAIResponsesModel)

        assert first is second
        assert issubclass(first, OpenAIResponsesModel)

    def test_non_class_passes_through(self):
        """`unittest.mock.patch` swaps a class for a non-type; don't crash."""
        from unittest.mock import MagicMock

        mock_cls = MagicMock()

        assert usage_normalized(mock_cls) is mock_cls


class TestBuildMantleModelInstallsNormalization:
    """The shared builder is the seam both `agents/` and `app_api` go through."""

    def test_responses_mode_model_is_normalized(self):
        from strands.models import OpenAIResponsesModel

        from apis.shared.models.mantle import MantleApiMode, build_mantle_model

        model = build_mantle_model(
            model_id="openai.gpt-5.6-sol",
            api_mode=MantleApiMode.RESPONSES,
            region="us-west-2",
        )

        assert isinstance(model, OpenAIResponsesModel)
        assert type(model) is usage_normalized(OpenAIResponsesModel)

    def test_chat_mode_model_is_normalized(self):
        from strands.models.openai import OpenAIModel

        from apis.shared.models.mantle import MantleApiMode, build_mantle_model

        model = build_mantle_model(
            model_id="openai.gpt-oss-120b",
            api_mode=MantleApiMode.CHAT_COMPLETIONS,
            region="us-west-2",
        )

        assert isinstance(model, OpenAIModel)
        assert type(model) is usage_normalized(OpenAIModel)


class TestAgentFactoryGeminiInstallsNormalization:
    """The factory is the only place a GeminiModel is built."""

    def test_gemini_model_is_normalized(self, monkeypatch):
        from strands.models.gemini import GeminiModel

        from agents.main_agent.core.agent_factory import AgentFactory
        from agents.main_agent.core.model_config import ModelConfig, ModelProvider

        monkeypatch.setenv("GOOGLE_GEMINI_API_KEY", "test-key")
        model = AgentFactory._create_gemini_model(
            ModelConfig(model_id="gemini-2.5-flash", provider=ModelProvider.GEMINI)
        )

        assert isinstance(model, GeminiModel)
        assert type(model) is usage_normalized(GeminiModel)
        assert _gemini_usage_chunk(model)["inputTokens"] == 1_000
