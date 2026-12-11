"""Write-time cache derivation in apis.shared.sessions.metadata:
``_derive_cache_observability`` (previous-row classification) and the
cache-efficiency counters ``_bump_session_aggregates`` adds to the session row.
"""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from apis.shared.sessions import metadata as md
from apis.shared.sessions.models import (
    MessageMetadata,
    ModelInfo,
    PricingSnapshot,
    TokenUsage,
)


NOW = datetime(2026, 7, 19, 12, 0, 0, tzinfo=timezone.utc)


def _metadata(input_t=100, output_t=50, cache_read=0, cache_write=0, with_pricing=True, prints=None, agent_id=None):
    pricing = None
    if with_pricing:
        pricing = PricingSnapshot(
            input_price_per_mtok=3.0,
            output_price_per_mtok=15.0,
            cache_write_price_per_mtok=3.75,
            cache_read_price_per_mtok=0.30,
            snapshot_at=NOW.isoformat(),
        )
    extra = {}
    if prints is not None:
        extra["prefixFingerprints"] = {
            "toolConfigHash": prints[0],
            "systemPromptHash": prints[1],
        }
    if agent_id is not None:
        extra["turnAgentId"] = agent_id
    return MessageMetadata(
        **extra,
        token_usage=TokenUsage(
            input_tokens=input_t,
            output_tokens=output_t,
            total_tokens=input_t + output_t,
            cache_read_input_tokens=cache_read,
            cache_write_input_tokens=cache_write,
        ),
        model_info=ModelInfo(
            model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
            model_name="Claude Sonnet 4.5",
            pricing_snapshot=pricing,
        ),
    )


class _FakeTable:
    """Fake DynamoDB table: query() serves the previous-cost-row lookup."""

    def __init__(self, prev_items=None):
        self._prev_items = prev_items or []
        self.query_kwargs = None
        self.update_kwargs = None

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return {"Items": self._prev_items}

    def update_item(self, **kwargs):
        self.update_kwargs = kwargs
        return {}


def _prev_row(seconds_ago, cache_read=0, cache_write=0, prints=None, agent_id=None):
    """A prior cost row. ``prints`` is (toolConfigHash, systemPromptHash)."""
    ts = (NOW - timedelta(seconds=seconds_ago)).isoformat()
    row = {
        "timestamp": ts,
        "tokenUsage": {
            "cacheReadInputTokens": Decimal(cache_read),
            "cacheWriteInputTokens": Decimal(cache_write),
        },
    }
    if prints is not None:
        row["prefixFingerprints"] = {
            "toolConfigHash": prints[0],
            "systemPromptHash": prints[1],
        }
    if agent_id is not None:
        row["turnAgentId"] = agent_id
    return row


class TestDeriveCacheObservability:
    def _derive(self, table, meta):
        return md._derive_cache_observability(
            session_id="sess-1",
            table=table,
            timestamp=NOW.isoformat(),
            message_metadata=meta,
        )

    def test_no_token_usage_returns_empty(self):
        meta = MessageMetadata(token_usage=None)
        assert self._derive(_FakeTable(), meta) == {}

    def test_first_write_without_previous_row(self):
        result = self._derive(_FakeTable(), _metadata(cache_write=5000))
        assert result["cacheStatus"] == "first_write"
        assert result["wastedUsd"] == 0.0
        assert "cacheGapSeconds" not in result

    def test_estimated_usage_is_never_classified(self):
        """An interrupted turn's cut call carries attributed cache buckets, not
        reported ones. Classifying them would put a confident `miss_avoidable`
        — the status that fires the AvoidableMiss alarm and starts a cache
        investigation — on numbers nobody measured."""
        table = _FakeTable([_prev_row(seconds_ago=60, cache_read=4000, cache_write=1000)])
        meta = _metadata(input_t=0, output_t=120, cache_write=6000)
        meta.usageEstimated = {"reason": "interrupted", "cacheSplit": "assumed_first_write"}

        result = self._derive(table, meta)

        assert result == {"cacheStatus": "estimated", "wastedUsd": 0.0}
        # Returned before the predecessor query: nothing to classify against.
        assert table.query_kwargs is None

    def test_an_estimated_row_still_anchors_the_next_call(self):
        """Its buckets are the best estimate of what was billed, so the call
        after it classifies against them like any predecessor."""
        table = _FakeTable([_prev_row(seconds_ago=20, cache_write=6000)])
        result = self._derive(table, _metadata(cache_read=6000, cache_write=80))
        assert result["cacheStatus"] == "hit"

    def test_hit_with_previous_row(self):
        table = _FakeTable([_prev_row(seconds_ago=30, cache_write=5000)])
        result = self._derive(table, _metadata(cache_read=5000, cache_write=100))
        assert result["cacheStatus"] == "hit"
        assert result["cacheGapSeconds"] == 30
        assert result["wastedUsd"] == 0.0

    def test_avoidable_miss_within_ttl_prices_waste(self):
        # Previous call cached 4000 + 1000 tokens; this call re-writes 6000
        # with zero read, 60s later → avoidable. Waste = min(6000, 5000)
        # tokens at the (3.75 - 0.30)/Mtok premium.
        table = _FakeTable([_prev_row(seconds_ago=60, cache_read=4000, cache_write=1000)])
        result = self._derive(table, _metadata(cache_write=6000))
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["cacheGapSeconds"] == 60
        assert result["wastedUsd"] == round((5000 / 1_000_000) * 3.45, 6)

    def test_ttl_expired_miss_beyond_gap(self):
        table = _FakeTable([_prev_row(seconds_ago=1200, cache_write=5000)])
        result = self._derive(table, _metadata(cache_write=6000))
        assert result["cacheStatus"] == "miss_ttl_expired"
        assert result["wastedUsd"] == 0.0

    def test_uncached_when_no_cache_activity(self):
        table = _FakeTable([_prev_row(seconds_ago=30)])
        result = self._derive(table, _metadata())
        assert result["cacheStatus"] == "uncached"

    def test_first_write_after_below_threshold_uncached_call(self):
        # Session whose prior calls were all below the minimum cacheable
        # prefix: the previous row shows zero cache activity, so this call's
        # write (crossing the threshold) is the expected first population —
        # not miss_avoidable, and never priced as waste.
        table = _FakeTable([_prev_row(seconds_ago=30)])
        result = self._derive(table, _metadata(cache_write=4122))
        assert result["cacheStatus"] == "first_write"
        assert result["wastedUsd"] == 0.0
        assert result["cacheGapSeconds"] == 30

    def test_query_reads_a_descending_window_of_recent_rows(self):
        """Newest-first, and wide enough to see past an interleaved mention turn.

        Was ``Limit=1`` until #753: the predecessor that decides the TTL question
        is the last call with the *same prefix*, which is not always the last
        call, so one row is not enough to answer it.
        """
        table = _FakeTable()
        self._derive(table, _metadata(cache_write=100))
        assert table.query_kwargs["IndexName"] == "SessionLookupIndex"
        assert table.query_kwargs["ScanIndexForward"] is False
        assert table.query_kwargs["Limit"] == md._CACHE_PREDECESSOR_LOOKBACK
        assert md._CACHE_PREDECESSOR_LOOKBACK > 1

    # --- #753: the TTL clock runs from the same-prefix predecessor ---------

    def test_interleaved_prefix_does_not_report_a_ttl_expiry_as_avoidable(self):
        """The bug: an `@`-mention between two plain turns hid the real expiry.

        Reproduces the measured dev case. The plain turn's own prefix was last
        written 320s ago (expired); a mention ran 100s ago under a *different*
        prefix. Classifying against "the previous call" saw 100s, called it
        avoidable, and booked real dollars of waste that nothing could have
        avoided.
        """
        table = _FakeTable([
            _prev_row(seconds_ago=100, cache_write=4000, prints=("agentcfg", "agentsys")),
            _prev_row(seconds_ago=320, cache_read=3000, cache_write=1000, prints=("basecfg", "basesys")),
        ])
        result = self._derive(
            table, _metadata(cache_write=6000, prints=("basecfg", "basesys"))
        )
        assert result["cacheStatus"] == "miss_ttl_expired"
        assert result["wastedUsd"] == 0.0
        # The chronology stays honest: 100s since the previous call, but the
        # entry that decided the verdict was 320s old.
        assert result["cacheGapSeconds"] == 100
        assert result["cachePrefixGapSeconds"] == 320

    def test_same_prefix_within_ttl_is_still_avoidable(self):
        """The fix must not suppress the bug class the metric exists for."""
        table = _FakeTable([
            _prev_row(seconds_ago=30, cache_write=4000, prints=("agentcfg", "agentsys")),
            _prev_row(seconds_ago=60, cache_read=4000, cache_write=1000, prints=("basecfg", "basesys")),
        ])
        result = self._derive(
            table, _metadata(cache_write=6000, prints=("basecfg", "basesys"))
        )
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["wastedUsd"] == round((5000 / 1_000_000) * 3.45, 6)
        assert result["cachePrefixGapSeconds"] == 60

    def test_no_same_prefix_predecessor_in_window_classifies_conservatively(self):
        """An unseen predecessor is treated as expired, never as avoidable.

        Under-reporting waste keeps the metric trustworthy; crying wolf is what
        made it useless.
        """
        table = _FakeTable([
            _prev_row(seconds_ago=10, cache_write=4000, prints=("othercfg", "othersys")),
        ])
        result = self._derive(
            table, _metadata(cache_write=6000, prints=("basecfg", "basesys"))
        )
        assert result["cacheStatus"] == "miss_ttl_expired"
        assert result["wastedUsd"] == 0.0

    def test_prefix_gap_omitted_when_it_equals_the_previous_call_gap(self):
        """No redundant field on the common path — same prefix, adjacent calls."""
        table = _FakeTable([
            _prev_row(seconds_ago=45, cache_read=4000, cache_write=1000, prints=("basecfg", "basesys")),
        ])
        result = self._derive(
            table, _metadata(cache_write=6000, prints=("basecfg", "basesys"))
        )
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["cacheGapSeconds"] == 45
        assert "cachePrefixGapSeconds" not in result

    def test_calls_without_fingerprints_fall_back_to_previous_call(self):
        """Hook disabled or a non-Bedrock provider: behave exactly as before #753."""
        table = _FakeTable([
            _prev_row(seconds_ago=60, cache_read=4000, cache_write=1000, prints=("basecfg", "basesys")),
        ])
        result = self._derive(table, _metadata(cache_write=6000))  # no prints
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["cacheGapSeconds"] == 60

    def test_partial_miss_when_a_sliver_read_masks_a_prefix_rewrite(self):
        # The compaction-spiral shape: the previous call cached 11k + 190k, and
        # this one reads back only the 11k tools+system segment while re-writing
        # the whole history 60s later. Before `partial_miss` this row said
        # `hit` / $0.00 — 56 times, for $27 of writes.
        table = _FakeTable([_prev_row(seconds_ago=60, cache_read=11_278, cache_write=190_000)])
        result = self._derive(table, _metadata(cache_read=11_278, cache_write=190_000))

        assert result["cacheStatus"] == "partial_miss"
        assert result["cacheGapSeconds"] == 60
        # The 11,278 tokens it did read come off the previously-cached cap.
        assert result["wastedUsd"] == round((190_000 / 1_000_000) * 3.45, 6)

    def test_a_healthy_turn_reading_its_prefix_is_still_a_hit(self):
        table = _FakeTable([_prev_row(seconds_ago=60, cache_read=190_000, cache_write=4_000)])
        result = self._derive(table, _metadata(cache_read=190_000, cache_write=4_000))

        assert result["cacheStatus"] == "hit"
        assert result["wastedUsd"] == 0.0

    def test_a_partial_miss_after_a_cold_gap_is_not_charged_as_waste(self):
        table = _FakeTable([_prev_row(seconds_ago=3600, cache_read=11_278, cache_write=190_000)])
        result = self._derive(table, _metadata(cache_read=11_278, cache_write=190_000))

        assert result["cacheStatus"] == "hit"
        assert result["wastedUsd"] == 0.0

    def test_failure_returns_empty_never_raises(self):
        class _Boom:
            def query(self, **kwargs):
                raise RuntimeError("dynamo down")

        assert self._derive(_Boom(), _metadata(cache_write=100)) == {}


class TestBumpSessionAggregatesCacheCounters:
    @pytest.fixture
    def session_lookup(self, monkeypatch):
        async def _fake_get_session(session_id, user_id, table):
            return {"SK": f"S#{session_id}"}

        monkeypatch.setattr(md, "_get_session_by_gsi", _fake_get_session)

    async def _bump(self, table, meta, observability):
        await md._bump_session_aggregates(
            session_id="sess-1",
            user_id="user-1",
            message_metadata=meta,
            table=table,
            cache_observability=observability,
        )

    @pytest.mark.asyncio
    async def test_adds_cache_counters_next_to_total_cost(self, session_lookup):
        table = _FakeTable()
        meta = _metadata(cache_read=4000, cache_write=1000)
        await self._bump(
            table, meta, {"cacheStatus": "miss_avoidable", "wastedUsd": 0.01725}
        )

        expr = table.update_kwargs["UpdateExpression"]
        values = table.update_kwargs["ExpressionAttributeValues"]
        for attr in (
            "totalCost :c",
            "totalCacheReadTokens :cacheRead",
            "totalCacheWriteTokens :cacheWrite",
            "avoidableMissCount :avoidableMiss",
            "wastedUsd :wasted",
        ):
            assert attr in expr
        assert values[":cacheRead"] == 4000
        assert values[":cacheWrite"] == 1000
        assert values[":avoidableMiss"] == 1
        assert values[":wasted"] == Decimal("0.01725")

    @pytest.mark.asyncio
    async def test_zero_deltas_when_not_avoidable(self, session_lookup):
        table = _FakeTable()
        await self._bump(table, _metadata(cache_read=4000), {"cacheStatus": "hit", "wastedUsd": 0.0})
        values = table.update_kwargs["ExpressionAttributeValues"]
        assert values[":avoidableMiss"] == 0
        assert values[":wasted"] == Decimal("0")

    @pytest.mark.asyncio
    async def test_missing_observability_defaults_to_zeroes(self, session_lookup):
        table = _FakeTable()
        await self._bump(table, _metadata(), None)
        values = table.update_kwargs["ExpressionAttributeValues"]
        assert values[":cacheRead"] == 0
        assert values[":cacheWrite"] == 0
        assert values[":avoidableMiss"] == 0
        assert values[":partialMiss"] == 0

    @pytest.mark.asyncio
    async def test_partial_misses_roll_up_as_a_split_of_the_wasted_total(
        self, session_lookup
    ):
        table = _FakeTable()
        meta = _metadata(cache_read=11_278, cache_write=190_000)
        await self._bump(table, meta, {"cacheStatus": "partial_miss", "wastedUsd": 0.437})

        expr = table.update_kwargs["UpdateExpression"]
        values = table.update_kwargs["ExpressionAttributeValues"]
        assert "partialMissCount :partialMiss" in expr
        assert "partialMissUsd :partialWasted" in expr
        assert values[":partialMiss"] == 1
        assert values[":avoidableMiss"] == 0
        # A subset, not a deduction: the dollars are in both.
        assert values[":wasted"] == Decimal("0.437")
        assert values[":partialWasted"] == Decimal("0.437")

    @pytest.mark.asyncio
    async def test_an_avoidable_miss_contributes_no_partial_miss_dollars(
        self, session_lookup
    ):
        table = _FakeTable()
        await self._bump(
            table, _metadata(cache_write=5000), {"cacheStatus": "miss_avoidable", "wastedUsd": 0.02}
        )
        values = table.update_kwargs["ExpressionAttributeValues"]
        assert values[":partialMiss"] == 0
        assert values[":wasted"] == Decimal("0.02")
        assert values[":partialWasted"] == Decimal("0")


class TestSessionPartialMissAccumulation:
    """The running per-session total the $5/24h alarm reads.

    The incident spent $27 over five days at ~$0.43 a turn — never enough to
    step a fleet-wide sum. The rollup bump is the only place that knows the
    session's cumulative figure, so it emits it from the values the update
    already returns rather than paying for another read.
    """

    @pytest.fixture
    def session_lookup(self, monkeypatch):
        async def _fake_get_session(session_id, user_id, table):
            return {"SK": f"S#{session_id}"}

        monkeypatch.setattr(md, "_get_session_by_gsi", _fake_get_session)

    class _ReturningTable(_FakeTable):
        def __init__(self, attributes):
            super().__init__()
            self._attributes = attributes

        def update_item(self, **kwargs):
            self.update_kwargs = kwargs
            return {"Attributes": self._attributes}

    @pytest.fixture
    def emf_output(self):
        """Capture the EMF logger's stdout lines.

        Not capsys: the logger binds its handler to sys.stdout at import time,
        before capsys swaps it out.
        """
        import io
        import logging

        from apis.shared.observability import emf

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(message)s"))
        emf._emf_logger.addHandler(handler)
        try:
            yield stream
        finally:
            emf._emf_logger.removeHandler(handler)

    async def _bump(self, table, observability):
        await md._bump_session_aggregates(
            session_id="sess-1",
            user_id="user-1",
            message_metadata=_metadata(cache_read=11_278, cache_write=190_000),
            table=table,
            cache_observability=observability,
        )

    @pytest.mark.asyncio
    async def test_the_bump_asks_for_the_updated_counters(self, session_lookup):
        table = self._ReturningTable({"partialMissUsd": Decimal("0")})
        await self._bump(table, {"cacheStatus": "partial_miss", "wastedUsd": 0.437})
        assert table.update_kwargs["ReturnValues"] == "UPDATED_NEW"

    @pytest.mark.asyncio
    async def test_emits_the_running_total_once_a_session_has_partial_miss_waste(
        self, session_lookup, emf_output
    ):
        table = self._ReturningTable(
            {"partialMissUsd": Decimal("6.11"), "partialMissCount": Decimal(14)}
        )
        await self._bump(table, {"cacheStatus": "partial_miss", "wastedUsd": 0.437})

        record = json.loads(emf_output.getvalue().strip())
        assert record["SessionPartialMissUsd"] == 6.11
        assert record["sessionId"] == "sess-1"
        assert record["sessionPartialMissCount"] == 14

    @pytest.mark.asyncio
    async def test_stays_silent_for_a_session_with_no_partial_miss_waste(
        self, session_lookup, emf_output
    ):
        # Almost every session. A metric that is 99% zeros makes the
        # Maximum-statistic alarm read as noise.
        table = self._ReturningTable({"partialMissUsd": Decimal("0")})
        await self._bump(table, {"cacheStatus": "hit", "wastedUsd": 0.0})
        assert emf_output.getvalue() == ""

    @pytest.mark.asyncio
    async def test_a_table_that_returns_nothing_is_not_an_error(self, session_lookup):
        # `_FakeTable` (and an older table client) returns no Attributes.
        table = _FakeTable()
        await self._bump(table, {"cacheStatus": "partial_miss", "wastedUsd": 0.437})
        assert table.update_kwargs is not None


class TestKillSwitch:
    """PROMPT_CACHE_OBSERVABILITY_ENABLED=false disables derivation and EMF."""

    def test_flag_default_and_parsing(self, monkeypatch):
        from apis.shared.observability import (
            PROMPT_CACHE_OBSERVABILITY_ENABLED_ENV,
            prompt_cache_observability_enabled,
        )

        monkeypatch.delenv(PROMPT_CACHE_OBSERVABILITY_ENABLED_ENV, raising=False)
        assert prompt_cache_observability_enabled() is True
        # Empty string (workflow env vars can materialize as "") stays enabled
        monkeypatch.setenv(PROMPT_CACHE_OBSERVABILITY_ENABLED_ENV, "")
        assert prompt_cache_observability_enabled() is True
        monkeypatch.setenv(PROMPT_CACHE_OBSERVABILITY_ENABLED_ENV, "FALSE")
        assert prompt_cache_observability_enabled() is False
        monkeypatch.setenv(PROMPT_CACHE_OBSERVABILITY_ENABLED_ENV, "true")
        assert prompt_cache_observability_enabled() is True

    def test_derivation_disabled_returns_empty(self, monkeypatch):
        monkeypatch.setenv("PROMPT_CACHE_OBSERVABILITY_ENABLED", "false")
        table = _FakeTable([_prev_row(seconds_ago=30, cache_write=5000)])
        result = md._derive_cache_observability(
            session_id="sess-1",
            table=table,
            timestamp=NOW.isoformat(),
            message_metadata=_metadata(cache_read=5000, cache_write=100),
        )
        assert result == {}

    def test_emf_disabled_emits_nothing(self, monkeypatch, capsys):
        monkeypatch.setenv("PROMPT_CACHE_OBSERVABILITY_ENABLED", "false")
        md._emit_cache_metrics(
            session_id="sess-1",
            message_metadata=_metadata(cache_read=1000, cache_write=200),
            cache_observability={"cacheStatus": "miss_avoidable", "wastedUsd": 0.01},
        )
        assert capsys.readouterr().out == ""


class TestAgentSwitchDimension:
    """#756 — whether a prefix re-write is *explained*.

    An `@`-mention hands one turn to a different Agent (Marketplace D11), swapping the
    system prompt and toolConfig and so genuinely re-writing the prefix. That is
    indistinguishable on the row from the nondeterministic-ordering regression the
    fingerprints exist to catch — both flip `toolConfigHash` and `systemPromptHash`
    together. The flag is what tells them apart.

    It never changes `cacheStatus` or `wastedUsd`: the tokens really were spent, and
    hiding them would understate the cost of mentions, which is worth measuring.
    """

    def _derive(self, table, meta):
        return md._derive_cache_observability(
            session_id="sess-1", table=table, timestamp=NOW.isoformat(),
            message_metadata=meta,
        )

    def test_a_mention_turn_is_flagged_as_switched(self):
        table = _FakeTable([_prev_row(30, cache_read=4000, agent_id=None)])
        result = self._derive(table, _metadata(cache_write=5000, agent_id="ast-mention"))

        assert result["agentSwitched"] is True
        # …and the spend is still reported in full.
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["wastedUsd"] > 0

    def test_returning_to_plain_chat_is_also_a_switch(self):
        """The turn *after* a mention pays a re-write too, and for the same reason."""
        table = _FakeTable([_prev_row(30, cache_read=4000, agent_id="ast-mention")])
        result = self._derive(table, _metadata(cache_write=5000, agent_id=None))

        assert result["agentSwitched"] is True

    def test_the_same_agent_twice_is_not_a_switch(self):
        """A bound conversation: every turn runs the same Agent, so a miss is unexplained
        and should stay that way — this is the case the metric exists to surface."""
        table = _FakeTable([_prev_row(30, cache_read=4000, agent_id="ast-bound")])
        result = self._derive(table, _metadata(cache_write=5000, agent_id="ast-bound"))

        assert "agentSwitched" not in result

    def test_plain_chat_throughout_is_not_a_switch(self):
        table = _FakeTable([_prev_row(30, cache_read=4000)])
        result = self._derive(table, _metadata(cache_write=5000))

        assert "agentSwitched" not in result

    def test_the_first_call_of_a_session_is_never_a_switch(self):
        """Nothing to have switched *from*."""
        result = self._derive(_FakeTable(), _metadata(cache_write=5000, agent_id="ast-1"))

        assert "agentSwitched" not in result

    def test_a_switch_that_still_hit_the_cache_is_flagged_but_costs_nothing(self):
        """The flag describes the turn, not the verdict — the rollup only counts it
        against a miss, so a hit contributes no explained waste."""
        table = _FakeTable([_prev_row(30, cache_read=4000, agent_id="ast-a")])
        result = self._derive(table, _metadata(cache_read=4000, agent_id="ast-b"))

        assert result["agentSwitched"] is True
        assert result["cacheStatus"] == "hit"
        assert result["wastedUsd"] == 0.0


class TestModelSwitchFlag:
    """A mid-conversation model switch keeps the conversation, and each model has its
    own cache, so the first call on the new model re-writes the prefix with unchanged
    fingerprints and classifies ``miss_avoidable``. ``modelSwitched`` says it was
    explained; like ``agentSwitched`` it never changes the verdict or the waste."""

    HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    SONNET = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"  # what _metadata() runs on

    def _derive(self, table, meta):
        return md._derive_cache_observability(
            session_id="sess-1", table=table, timestamp=NOW.isoformat(),
            message_metadata=meta,
        )

    def _prev(self, model_id, **kwargs):
        row = _prev_row(30, cache_read=4000, prints=("t", "s"), **kwargs)
        row["modelInfo"] = {"modelId": model_id}
        return row

    def test_a_call_on_a_different_model_is_flagged_and_still_priced_as_waste(self):
        table = _FakeTable([self._prev(self.HAIKU)])
        result = self._derive(table, _metadata(cache_write=5000, prints=("t", "s")))

        assert result["modelSwitched"] is True
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["wastedUsd"] > 0

    def test_the_same_model_twice_is_not_a_switch(self):
        table = _FakeTable([self._prev(self.SONNET)])
        result = self._derive(table, _metadata(cache_write=5000, prints=("t", "s")))

        assert "modelSwitched" not in result

    def test_a_previous_row_without_a_model_is_not_a_switch(self):
        """Nothing to compare against; flagging would hide a real regression."""
        table = _FakeTable([_prev_row(30, cache_read=4000, prints=("t", "s"))])
        result = self._derive(table, _metadata(cache_write=5000, prints=("t", "s")))

        assert "modelSwitched" not in result

    def test_the_first_call_of_a_session_is_never_a_switch(self):
        result = self._derive(_FakeTable(), _metadata(cache_write=5000, prints=("t", "s")))

        assert "modelSwitched" not in result



class TestRewoundFlag:
    """Rewind spec §6: the first call after a rewind re-sends a shorter history, so
    past the TTL it reads tools + system and re-writes the history — a
    ``partial_miss`` that is the user's choice, not a regression. ``rewound`` says
    so; like ``agentSwitched`` it never changes the verdict or the waste."""

    def _derive(self, table, meta):
        return md._derive_cache_observability(
            session_id="sess-1", table=table, timestamp=NOW.isoformat(),
            message_metadata=meta,
        )

    def _meta(self, epoch, **kwargs):
        meta = _metadata(**kwargs)
        if epoch:
            meta = MessageMetadata(**{**meta.model_dump(by_alias=True), "rewindEpoch": epoch})
        return meta

    def test_the_first_call_after_a_rewind_is_flagged(self):
        table = _FakeTable([_prev_row(30, cache_read=4000)])
        result = self._derive(table, self._meta(1, cache_read=1000, cache_write=3000))

        assert result["rewound"] is True
        assert "cacheStatus" in result

    def test_later_calls_at_the_same_epoch_are_not(self):
        prev = _prev_row(30, cache_read=4000)
        prev["rewindEpoch"] = Decimal(1)
        result = self._derive(_FakeTable([prev]), self._meta(1, cache_read=4000))

        assert "rewound" not in result

    def test_a_session_never_rewound_carries_no_flag(self):
        result = self._derive(_FakeTable([_prev_row(30, cache_read=4000)]), self._meta(0, cache_read=4000))

        assert "rewound" not in result


class TestDeliberateRewriteFlags:
    """A compaction cut or a document offload / rehydrate / image restore changes the
    call's bytes on purpose before it is sent. ``compactionRewrite`` /
    ``documentRewrite`` say so, read from the call's own ``compactionEvents``; like
    ``agentSwitched`` they never change the verdict or the waste."""

    def _derive(self, events, cache_read=0, cache_write=5000):
        meta = _metadata(cache_read=cache_read, cache_write=cache_write, prints=("t", "s"))
        meta.__pydantic_extra__["compactionEvents"] = events
        table = _FakeTable([_prev_row(30, cache_read=40000, prints=("t", "s"))])
        return md._derive_cache_observability(
            session_id="sess-1", table=table, timestamp=NOW.isoformat(), message_metadata=meta,
        )

    def test_a_parked_cut_applied_at_the_head_of_turn_is_a_compaction_rewrite(self):
        result = self._derive([{"kind": "applied", "checkpoint": 4, "promoted": 1}])

        assert result["compactionRewrite"] is True
        assert "documentRewrite" not in result
        assert result["cacheStatus"] == "miss_avoidable"
        assert result["wastedUsd"] > 0

    def test_a_document_offload_is_a_document_rewrite_on_a_partial_miss_too(self):
        result = self._derive([{"kind": "document_offload", "documents": 1}], cache_read=1500, cache_write=60000)

        assert result["cacheStatus"] == "partial_miss"
        assert result["documentRewrite"] is True
        assert "compactionRewrite" not in result
        assert result["wastedUsd"] > 0

    @pytest.mark.parametrize("kind", ["document_rehydrated", "image_restored", "document_stripped"])
    def test_restore_time_document_kinds_are_document_rewrites(self, kind):
        assert self._derive([{"kind": kind}])["documentRewrite"] is True

    @pytest.mark.parametrize("kind", ["checkpoint", "forced", "floor_unreachable"])
    def test_a_post_turn_decision_does_not_explain_the_call_it_lands_on(self, kind):
        """Decided after the call was sent, so it cannot be why that call missed."""
        result = self._derive([{"kind": kind, "checkpoint": 4}])

        assert "compactionRewrite" not in result
        assert "documentRewrite" not in result

    def test_no_events_and_malformed_events_flag_nothing(self):
        for events in (None, [], "applied", [None, 3, {"nokind": 1}]):
            result = self._derive(events)
            assert "compactionRewrite" not in result and "documentRewrite" not in result


class TestOpenAiResponsesCacheWindow:
    """The classifier measures an OpenAI Responses call against the window the
    transport actually asked for: 30 minutes in explicit mode, the measured
    10 minutes otherwise."""

    def _derive(self, gap_seconds, monkeypatch, explicit=None):
        if explicit is not None:
            monkeypatch.setenv("BEDROCK_RESPONSES_EXPLICIT_CACHE_ENABLED", "true" if explicit else "false")
        meta = _metadata(cache_write=30000, prints=("t", "s"))
        meta.model_info.provider = "bedrock-responses"
        meta.model_info.model_id = "global.openai.gpt-6.1-sol"
        table = _FakeTable([_prev_row(gap_seconds, cache_read=30000, prints=("t", "s"))])
        return md._derive_cache_observability(
            session_id="sess-1", table=table, timestamp=NOW.isoformat(), message_metadata=meta,
        )

    def test_a_fifteen_minute_gap_in_implicit_mode_is_an_expiry(self, monkeypatch):
        assert self._derive(900, monkeypatch)["cacheStatus"] == "miss_ttl_expired"

    def test_a_five_minute_gap_in_implicit_mode_is_still_avoidable(self, monkeypatch):
        assert self._derive(400, monkeypatch)["cacheStatus"] == "miss_avoidable"

    def test_explicit_mode_keeps_the_thirty_minute_window(self, monkeypatch):
        assert self._derive(900, monkeypatch, explicit=True)["cacheStatus"] == "miss_avoidable"
