"""What the cost row says about the model call a Stop cut off.

The reproduction (dev session e31c51ad, 2026-10-20): a long answer stopped at
~9s after ~200 words had rendered. The row read 39,992 input tokens, **zero**
output, no cache buckets and ``cacheStatus: "uncached"``, priced at the plain
uncached input rate — while the next call in that same conversation reported
``cacheReadInputTokens: 39,972``, proving a cache *write* had happened on the
cut call and been billed at 1.25x base. About $0.013 of a real $0.055 went
unrecorded, and the same figure feeds the user's quota.

These cover the three parts separately: the pure bucket attribution, the
output count, and what the whole thing reports with and without a provider
usage block.
"""

from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from agents.main_agent.streaming import interrupted_usage as iu


class TestAttributeInputTokens:
    """With cachePoints on the request, plain `inputTokens` is the one bucket
    that cannot be right: Bedrock bills an uncached prefix as a write and a
    cached one as a read, never as plain input."""

    def test_no_cache_points_keeps_plain_input(self):
        buckets, method = iu.attribute_input_tokens(
            40_000, cache_points_sent=False, prior_cached_prefix=None
        )
        assert buckets == {
            "inputTokens": 40_000,
            "cacheReadInputTokens": 0,
            "cacheWriteInputTokens": 0,
        }
        assert method == iu.METHOD_UNCACHED

    def test_a_prompt_below_the_minimum_cacheable_prefix_is_plain_input(self):
        """A cachePoint on a short prompt is ignored and the prompt is billed
        as plain input, so the cache buckets must stay empty."""
        buckets, method = iu.attribute_input_tokens(
            iu.DEFAULT_MIN_CACHEABLE_PREFIX_TOKENS - 1,
            cache_points_sent=True,
            prior_cached_prefix=None,
        )
        assert buckets["inputTokens"] == iu.DEFAULT_MIN_CACHEABLE_PREFIX_TOKENS - 1
        assert buckets["cacheWriteInputTokens"] == 0
        assert method == iu.METHOD_BELOW_MINIMUM

    def test_the_floor_is_the_one_passed_not_a_global(self):
        """3,729 tokens clears a 1,024 floor and not Haiku 4.5's 4,096 — the
        dev case, where the next call read nothing from cache."""
        below, method = iu.attribute_input_tokens(
            3_729, cache_points_sent=True, prior_cached_prefix=None, min_cacheable_tokens=4_096
        )
        assert below == {"inputTokens": 3_729, "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0}
        assert method == iu.METHOD_BELOW_MINIMUM

        above, method = iu.attribute_input_tokens(
            3_729, cache_points_sent=True, prior_cached_prefix=None, min_cacheable_tokens=1_024
        )
        assert above["cacheWriteInputTokens"] == 3_729
        assert method == iu.METHOD_FIRST_WRITE

    def test_a_prompt_exactly_at_the_minimum_is_cached(self):
        buckets, method = iu.attribute_input_tokens(
            4_096, cache_points_sent=True, prior_cached_prefix=None, min_cacheable_tokens=4_096
        )
        assert buckets["cacheWriteInputTokens"] == 4_096
        assert method == iu.METHOD_FIRST_WRITE


class TestMinCacheablePrefixTokens:
    """Bedrock's explicit-caching table, read out of every spelling of a Claude
    id this stack sends: bare, `us.`/`global.` profiles, `-v1:0` suffixes."""

    @pytest.mark.parametrize(
        "model_id, minimum",
        [
            # The curated catalog's ids.
            ("us.anthropic.claude-haiku-4-5-20251001-v1:0", 4_096),
            ("us.anthropic.claude-opus-4-7", 4_096),
            ("us.anthropic.claude-sonnet-4-6", 1_024),
            ("global.anthropic.claude-sonnet-5", 1_024),
            ("us.anthropic.claude-opus-5-5", 512),
            ("global.anthropic.claude-fable-5-1", 512),
            ("global.anthropic.claude-fable-5-2", 512),
            ("us.anthropic.claude-fable-5-2", 512),
            # The rest of the table.
            ("anthropic.claude-opus-4-6-v1", 4_096),
            ("anthropic.claude-opus-4-5-20251101-v1:0", 4_096),
            ("anthropic.claude-opus-4-8", 1_024),
            ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", 1_024),
            ("anthropic.claude-sonnet-5-5", 512),
            ("us.anthropic.claude-opus-5-6", 512),
            ("us.anthropic.claude-sonnet-5-6", 512),
            ("anthropic.claude-haiku-5-5", 512),
            ("anthropic.claude-opus-5", 512),
            ("anthropic.claude-fable-5", 512),
            ("anthropic.claude-mythos-5-1", 512),
            ("anthropic.claude-mythos-5-2", 512),
            ("anthropic.claude-3-7-sonnet-20250219-v1:0", 1_024),
            ("anthropic.claude-3-5-sonnet-20241022-v2:0", 1_024),
        ],
    )
    def test_named_models(self, model_id, minimum):
        assert iu.min_cacheable_prefix_tokens(model_id) == minimum

    def test_case_does_not_matter(self):
        assert iu.min_cacheable_prefix_tokens("US.ANTHROPIC.CLAUDE-HAIKU-4-5-20251001-V1:0") == 4_096

    def test_sonnet_5_is_not_sonnet_5_5(self):
        """The bare major must not borrow its successor's 512."""
        assert iu.min_cacheable_prefix_tokens("anthropic.claude-sonnet-5") == 1_024
        assert iu.min_cacheable_prefix_tokens("anthropic.claude-sonnet-5-5") == 512

    def test_a_date_suffix_is_not_read_as_a_minor_version(self):
        assert iu.min_cacheable_prefix_tokens("anthropic.claude-opus-5-20260101-v1:0") == 512

    @pytest.mark.parametrize(
        "model_id",
        [
            None,
            "",
            "anthropic.claude-opus-9-9",
            "arn:aws:bedrock:us-west-2:123456789012:application-inference-profile/abc123",
            "amazon.nova-micro-v1:0",
        ],
    )
    def test_anything_unnamed_falls_back_to_the_default(self, model_id):
        assert iu.min_cacheable_prefix_tokens(model_id) == iu.DEFAULT_MIN_CACHEABLE_PREFIX_TOKENS

    def test_the_reproduced_case_is_a_cache_write(self):
        """No call in this process reported usage — a first turn — so the
        prefix was not in cache and the request wrote it."""
        buckets, method = iu.attribute_input_tokens(
            39_992, cache_points_sent=True, prior_cached_prefix=None
        )
        assert buckets == {
            "inputTokens": 0,
            "cacheReadInputTokens": 0,
            "cacheWriteInputTokens": 39_992,
        }
        assert method == iu.METHOD_FIRST_WRITE

    def test_a_prior_call_splits_the_prompt_into_read_plus_appended_tail(self):
        buckets, method = iu.attribute_input_tokens(
            40_500, cache_points_sent=True, prior_cached_prefix=39_972
        )
        assert buckets == {
            "inputTokens": 0,
            "cacheReadInputTokens": 39_972,
            "cacheWriteInputTokens": 528,
        }
        assert method == iu.METHOD_PRIOR_CALL

    def test_a_prior_prefix_larger_than_the_prompt_is_clamped(self):
        """Never a negative bucket, which the calculator would credit against
        the bill."""
        buckets, _ = iu.attribute_input_tokens(
            5_000, cache_points_sent=True, prior_cached_prefix=9_000
        )
        assert buckets["cacheReadInputTokens"] == 5_000
        assert buckets["cacheWriteInputTokens"] == 0


class TestLastReportedCachedPrefix:
    def _assistant(self, **usage: int) -> dict:
        return {"role": "assistant", "content": [], "metadata": {"usage": usage}}

    def test_none_without_any_reported_usage(self):
        messages = [{"role": "user", "content": []}, {"role": "assistant", "content": []}]
        assert iu.last_reported_cached_prefix(messages) is None

    def test_reads_the_newest_reporting_assistant_message(self):
        messages = [
            self._assistant(cacheReadInputTokens=0, cacheWriteInputTokens=1_000),
            {"role": "user", "content": []},
            self._assistant(cacheReadInputTokens=1_000, cacheWriteInputTokens=400),
            {"role": "user", "content": []},
        ]
        # The prefix Bedrock held once that call answered: read + write.
        assert iu.last_reported_cached_prefix(messages) == 1_400

    def test_a_call_with_no_cache_activity_reports_no_prefix(self):
        messages = [self._assistant(inputTokens=800, outputTokens=20)]
        assert iu.last_reported_cached_prefix(messages) is None

    def test_a_non_list_is_tolerated(self):
        assert iu.last_reported_cached_prefix(None) is None


class _CountingModel:
    """Stands in for ``CountTokensBedrockModel``: an authoritative counter
    whose answers are scripted."""

    def __init__(self, answers: List[Optional[int]]) -> None:
        self.config = {"model_id": "anthropic.fake-v1", "use_native_token_count": True}
        self._answers = list(answers)
        self.calls: List[Any] = []

    def native_count_tokens(self, messages, tool_specs=None, system_prompt_content=None):
        self.calls.append(messages)
        return self._answers.pop(0) if self._answers else None


@pytest.fixture(autouse=True)
def _no_probe_memo():
    """The probe weight is memoised process-wide per model id; these tests
    script different answers for the same id."""
    from agents.main_agent.session.hooks import context_attribution

    context_attribution.clear_probe_baselines()
    yield
    context_attribution.clear_probe_baselines()


class TestCountOutputTokens:
    @pytest.mark.asyncio
    async def test_a_native_count_subtracts_the_message_framing(self, monkeypatch):
        from agents.main_agent.session.hooks import context_attribution

        monkeypatch.setattr(
            context_attribution, "_token_count_is_authoritative", lambda model: True
        )
        # The framed partial, then the probe's own weight.
        model = _CountingModel([312, 12])

        tokens, method = await iu._count_output_tokens(
            SimpleNamespace(model=model), "a stopped answer"
        )

        assert (tokens, method) == (300, iu.METHOD_NATIVE_COUNT)

    @pytest.mark.asyncio
    async def test_a_count_that_cannot_be_had_falls_back_to_the_estimate(self, monkeypatch):
        from agents.main_agent.session.hooks import context_attribution

        monkeypatch.setattr(
            context_attribution, "_token_count_is_authoritative", lambda model: True
        )
        model = _CountingModel([None])

        text = "x" * 400
        tokens, method = await iu._count_output_tokens(SimpleNamespace(model=model), text)

        assert (tokens, method) == (100, iu.METHOD_ESTIMATE)

    @pytest.mark.asyncio
    async def test_no_partial_means_no_output(self):
        assert await iu._count_output_tokens(SimpleNamespace(model=None), "") == (
            0,
            iu.METHOD_STREAMED_TEXT,
        )


class TestBuildInterruptedCallUsage:
    def _agent(self, messages=None):
        return SimpleNamespace(model=None, messages=messages or [])

    def _wrapper(self, caching: bool, model_id: str | None = None):
        config = SimpleNamespace(
            bedrock_cache_points_supported=lambda: caching,
            caching_enabled=caching,
        )
        if model_id is not None:
            config.model_id = model_id
        return SimpleNamespace(model_config=config)

    @pytest.mark.asyncio
    async def test_a_short_stop_on_haiku_4_5_stays_plain_input(self, monkeypatch):
        """The dev reproduction (2026-10-22): a 3,729-token first turn on
        Haiku 4.5, stopped mid-answer. Its follow-up read 0 tokens from cache,
        so Bedrock billed this prompt as plain input — not the write a 1,024
        floor attributed it to."""
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: 3_729,
        )

        result = await iu.build_interrupted_call_usage(
            strands_agent=self._agent(),
            wrapper=self._wrapper(caching=True, model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0"),
            partial_text="",
        )

        assert result["usage"]["inputTokens"] == 3_729
        assert result["usage"]["cacheWriteInputTokens"] == 0
        assert result["usageEstimate"]["cacheSplit"] == iu.METHOD_BELOW_MINIMUM

    @pytest.mark.asyncio
    async def test_the_same_prompt_on_a_512_token_model_is_a_write(self, monkeypatch):
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: 3_729,
        )

        result = await iu.build_interrupted_call_usage(
            strands_agent=self._agent(),
            wrapper=self._wrapper(caching=True, model_id="us.anthropic.claude-opus-5-5"),
            partial_text="",
        )

        assert result["usage"]["cacheWriteInputTokens"] == 3_729
        assert result["usageEstimate"]["cacheSplit"] == iu.METHOD_FIRST_WRITE

    @pytest.mark.asyncio
    async def test_the_reproduced_row_after_the_fix(self, monkeypatch):
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: 39_992,
        )

        result = await iu.build_interrupted_call_usage(
            strands_agent=self._agent(),
            wrapper=self._wrapper(caching=True),
            partial_text="x" * 800,
        )

        # The prompt sits in the bucket Bedrock billed it from, and the
        # answer the user watched render is no longer zero.
        assert result["usage"] == {
            "inputTokens": 0,
            "cacheReadInputTokens": 0,
            "cacheWriteInputTokens": 39_992,
            "outputTokens": 200,
            "totalTokens": 40_192,
        }
        # Every figure names what produced it; nothing here is presented as
        # a measurement.
        assert result["usageEstimate"] == {
            "reason": "interrupted",
            "inputTokens": iu.METHOD_PROJECTION,
            "outputTokens": iu.METHOD_ESTIMATE,
            "cacheSplit": iu.METHOD_FIRST_WRITE,
        }

    @pytest.mark.asyncio
    async def test_a_mid_turn_stop_reads_the_prefix_its_predecessor_left(self, monkeypatch):
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: 40_500,
        )
        messages = [{
            "role": "assistant",
            "content": [],
            "metadata": {"usage": {"cacheReadInputTokens": 39_972, "cacheWriteInputTokens": 28}},
        }]

        result = await iu.build_interrupted_call_usage(
            strands_agent=self._agent(messages),
            wrapper=self._wrapper(caching=True),
            partial_text="",
        )

        assert result["usage"]["cacheReadInputTokens"] == 40_000
        assert result["usage"]["cacheWriteInputTokens"] == 500
        assert result["usage"]["outputTokens"] == 0
        assert result["usageEstimate"]["cacheSplit"] == iu.METHOD_PRIOR_CALL

    @pytest.mark.asyncio
    async def test_no_projection_means_no_row(self, monkeypatch):
        """Nothing establishes the prompt size, so there is no honest row to
        write — the pre-existing behaviour, kept."""
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: None,
        )

        assert await iu.build_interrupted_call_usage(
            strands_agent=self._agent(),
            wrapper=self._wrapper(caching=True),
            partial_text="some words",
        ) is None

    @pytest.mark.asyncio
    async def test_a_wrapper_with_no_model_config_claims_no_cache_activity(self, monkeypatch):
        monkeypatch.setattr(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            lambda agent: 5_000,
        )

        result = await iu.build_interrupted_call_usage(
            strands_agent=self._agent(),
            wrapper=SimpleNamespace(),
            partial_text="",
        )

        assert result["usage"]["inputTokens"] == 5_000
        assert result["usageEstimate"]["cacheSplit"] == iu.METHOD_UNCACHED


class TestBuildSideCallUsage:
    """A cancelled handoff brief (agent-handoffs-and-consults.md §4.5.1): the source's last request
    plus one appended message, cut off by a send in the source before usage arrived.

    Dev, 2026-11-04: a completed brief on a 2-turn source read 9,203 (turn 2's whole write) and
    wrote 572 (turn 2's 326-token answer plus the instruction). A preempted brief on the same
    shape wrote no row at all, though 17 text deltas had streamed.
    """

    def _wrapper(self, caching: bool = True, model_id: str | None = None):
        config = SimpleNamespace(bedrock_cache_points_supported=lambda: caching, caching_enabled=caching)
        if model_id is not None:
            config.model_id = model_id
        return SimpleNamespace(model_config=config)

    def _history(self, usage):
        return [
            {"role": "user", "content": [{"text": "plan BIO 101"}]},
            {"role": "assistant", "content": [{"text": "Week 1"}], "metadata": {"usage": {"inputTokens": 4_021}}},
            {"role": "user", "content": [{"text": "add assessments"}]},
            {"role": "assistant", "content": [{"text": "Added."}], "metadata": {"usage": usage}},
        ]

    @pytest.mark.asyncio
    async def test_reads_the_last_calls_entry_and_writes_what_was_added_since(self):
        history = self._history(
            {"inputTokens": 3, "outputTokens": 326, "cacheReadInputTokens": 0, "cacheWriteInputTokens": 9_203}
        )

        result = await iu.build_side_call_usage(
            strands_agent=SimpleNamespace(model=None),
            wrapper=self._wrapper(),
            history=history,
            appended_text="x" * 984,
            partial_text="y" * 68,
        )

        # Prompt = the last call's 9,206 + its 326-token answer + the 246-token instruction.
        assert result["usage"] == {
            "inputTokens": 0,
            "cacheReadInputTokens": 9_203,
            "cacheWriteInputTokens": 575,
            "outputTokens": 17,
            "totalTokens": 9_795,
        }
        assert result["usageEstimate"] == {
            "reason": "interrupted",
            "inputTokens": iu.METHOD_PRIOR_PROMPT,
            "outputTokens": iu.METHOD_ESTIMATE,
            "cacheSplit": iu.METHOD_PRIOR_CALL,
        }

    @pytest.mark.asyncio
    async def test_a_history_with_no_reported_usage_means_no_row(self):
        """A conversation restored into a fresh container: nothing sizes the prompt honestly."""
        history = [
            {"role": "user", "content": [{"text": "plan"}]},
            {"role": "assistant", "content": [{"text": "Week 1"}]},
        ]

        assert await iu.build_side_call_usage(
            strands_agent=SimpleNamespace(model=None),
            wrapper=self._wrapper(),
            history=history,
            appended_text="instruction",
            partial_text="some words",
        ) is None

    @pytest.mark.asyncio
    async def test_a_source_below_the_cache_floor_stays_plain_input(self):
        history = self._history(
            {"inputTokens": 2_000, "outputTokens": 100, "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0}
        )

        result = await iu.build_side_call_usage(
            strands_agent=SimpleNamespace(model=None),
            wrapper=self._wrapper(model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0"),
            history=history,
            appended_text="x" * 400,
            partial_text="",
        )

        assert result["usage"]["inputTokens"] == 2_200
        assert result["usage"]["cacheWriteInputTokens"] == 0
        assert result["usageEstimate"]["cacheSplit"] == iu.METHOD_BELOW_MINIMUM
