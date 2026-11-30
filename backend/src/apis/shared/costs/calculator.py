"""Cost calculation service for computing message costs from token usage and pricing.

This module handles:
- Cost calculation from token usage and pricing data
- Cache savings calculations (Bedrock only)
- Multi-provider cost support (Bedrock, OpenAI, Gemini)
"""

from typing import Any, Dict, Optional, Tuple
from .models import CostBreakdown


class CostCalculator:
    """Calculate costs from token usage and pricing"""

    # Bedrock's cache-write premium for a 1-hour TTL, as a multiple of the
    # model's base input rate (5m is 1.25x — that is what the catalog's
    # cacheWritePricePerMtok already carries). See the prompt-cache contract
    # in CLAUDE.md.
    LONG_TTL_CACHE_WRITE_MULTIPLIER = 2.0

    # Pricing keys a long-context call multiplies. Input and both cache buckets
    # share one multiplier and output has its own: that is the shape of every
    # card with a long-context row today (Haiku 5.5 is 5x / 5x, the OpenAI
    # family 2x / 1.5x), and the 1h cache write follows automatically because
    # it is derived from the input rate.
    _LONG_CONTEXT_INPUT_KEYS = ("inputPricePerMtok", "cacheReadPricePerMtok", "cacheWritePricePerMtok")
    _LONG_CONTEXT_OUTPUT_KEYS = ("outputPricePerMtok",)

    @staticmethod
    def prompt_tokens(usage: Dict[str, int]) -> int:
        """The tokens a long-context threshold is measured against.

        Input plus cache read plus cache write: the whole prompt, however much
        of it was cached. Output is repriced on a long-context call but does not
        count toward the line. Dev's Cost Explorer settles it: Haiku 5.5 billed
        8-token-input calls on its long-context row whenever their cache reads
        took the prompt past 100,000.
        """
        return int(
            (usage.get("inputTokens") or 0)
            + (usage.get("cacheReadInputTokens") or 0)
            + (usage.get("cacheWriteInputTokens") or 0)
        )

    @staticmethod
    def is_long_context(usage: Dict[str, int], pricing: Dict[str, Any]) -> bool:
        """Whether this call bills on the model's long-context row.

        True only when the pricing names a threshold and the prompt EXCEEDS it
        (the cards say "over 100,000" / "more than 272K", so exactly at the
        line is still standard).
        """
        threshold = pricing.get("longContextThresholdTokens")
        if not threshold or threshold <= 0:
            return False
        return CostCalculator.prompt_tokens(usage) > threshold

    @staticmethod
    def rates_for_call(usage: Dict[str, int], pricing: Dict[str, Any]) -> Dict[str, Any]:
        """The pricing dict this call is actually billed at.

        The one place the long-context rule lives. A call under the model's
        threshold (or on a model with none) gets ``pricing`` back unchanged; one
        over it gets every rate multiplied by the row's long-context multiplier
        for that bucket. Everything that prices a call — its cost, its
        ``wastedUsd``, its cache savings — reads its rates from here, so quota,
        the rollups and the release ledger agree with the bill.
        """
        if not CostCalculator.is_long_context(usage, pricing):
            return pricing
        input_multiplier = pricing.get("longContextInputMultiplier") or 1.0
        output_multiplier = pricing.get("longContextOutputMultiplier") or 1.0
        effective = dict(pricing)
        for key in CostCalculator._LONG_CONTEXT_INPUT_KEYS:
            if effective.get(key) is not None:
                effective[key] = effective[key] * input_multiplier
        for key in CostCalculator._LONG_CONTEXT_OUTPUT_KEYS:
            if effective.get(key) is not None:
                effective[key] = effective[key] * output_multiplier
        return effective

    @staticmethod
    def calculate_message_cost(
        usage: Dict[str, int],
        pricing: Dict[str, float],
        *,
        long_ttl_static_prefix_tokens: Optional[int] = None,
        long_ttl_write_tokens: Optional[int] = None,
    ) -> Tuple[float, CostBreakdown]:
        """
        Calculate cost for a single message

        Args:
            usage: Token usage dict with inputTokens, outputTokens, etc.
            pricing: Pricing dict with inputPricePerMtok, etc.
            long_ttl_static_prefix_tokens: When the turn ran with the 1h TTL on
                the static (tools + system) cachePoints, the size of that static
                segment. Cache writes that cover it are billed at the 1h premium
                (2x base) instead of the 5m one. Which part of the write was
                static is inferred from the read: a static segment that was
                read (cacheRead >= static) was not written, so the write is all
                history at 5m; otherwise the unread remainder of the static
                segment was written at 1h. ``None`` (the default) prices every
                cache write at the catalog's 5m rate — today's behavior.
            long_ttl_write_tokens: The exact share of ``cacheWriteInputTokens``
                written with the 1h TTL, when the provider reports it (Anthropic
                usage's ``cache_creation.ephemeral_1h_input_tokens``). Billed at
                the 1h premium, the rest of the write at the 5m rate. Takes
                precedence over ``long_ttl_static_prefix_tokens``, which only
                infers the split. Clamped to the write total.

        Returns:
            Tuple of (total_cost, cost_breakdown)

        Example:
            ```python
            usage = {
                "inputTokens": 1000,
                "outputTokens": 500,
                "cacheReadInputTokens": 200,
                "cacheWriteInputTokens": 100
            }
            pricing = {
                "inputPricePerMtok": 3.0,
                "outputPricePerMtok": 15.0,
                "cacheReadPricePerMtok": 0.30,
                "cacheWritePricePerMtok": 3.75
            }
            total_cost, breakdown = CostCalculator.calculate_message_cost(usage, pricing)
            # total_cost = 0.010035
            # breakdown.inputCost = 0.0021
            # breakdown.outputCost = 0.0075
            # breakdown.cacheReadCost = 0.00006
            # breakdown.cacheWriteCost = 0.000375
            ```
        """
        # Extract token counts (default to 0 if not present or None)
        input_tokens = usage.get("inputTokens") or 0
        output_tokens = usage.get("outputTokens") or 0
        cache_read_tokens = usage.get("cacheReadInputTokens") or 0
        cache_write_tokens = usage.get("cacheWriteInputTokens") or 0

        # A prompt over the model's long-context threshold bills every bucket
        # on the long-context row (see `rates_for_call`).
        long_context = CostCalculator.is_long_context(usage, pricing)
        pricing = CostCalculator.rates_for_call(usage, pricing)

        # Extract pricing (default to 0 if not present or None)
        # Note: dict.get() with default only handles missing keys, not None values
        input_price = pricing.get("inputPricePerMtok") or 0.0
        output_price = pricing.get("outputPricePerMtok") or 0.0
        cache_read_price = pricing.get("cacheReadPricePerMtok") or 0.0
        cache_write_price = pricing.get("cacheWritePricePerMtok") or 0.0

        # Important: When cache tokens are present, they are NOT included in inputTokens
        # The model returns:
        # - inputTokens: non-cached standard input tokens only
        # - cacheReadInputTokens: tokens read from cache
        # - cacheWriteInputTokens: tokens written to cache
        # Total input = inputTokens + cacheReadInputTokens + cacheWriteInputTokens
        #
        # That is the Bedrock Converse convention. The OpenAI family reports an
        # *inclusive* inputTokens instead, so its usage is rewritten to this
        # shape at the model seam — see apis/shared/models/usage_normalization.py.
        # Feeding raw OpenAI usage in here bills every cached token twice.

        # Calculate costs (per million tokens)
        input_cost = (input_tokens / 1_000_000) * input_price
        output_cost = (output_tokens / 1_000_000) * output_price
        cache_read_cost = (cache_read_tokens / 1_000_000) * cache_read_price

        long_ttl_written = 0
        if long_ttl_write_tokens is not None:
            long_ttl_written = max(0, min(cache_write_tokens, int(long_ttl_write_tokens)))
        elif long_ttl_static_prefix_tokens and long_ttl_static_prefix_tokens > 0 and cache_write_tokens > 0:
            long_ttl_written = max(0, min(cache_write_tokens, int(long_ttl_static_prefix_tokens) - cache_read_tokens))
        long_ttl_write_price = input_price * CostCalculator.LONG_TTL_CACHE_WRITE_MULTIPLIER
        cache_write_cost = (
            (long_ttl_written / 1_000_000) * long_ttl_write_price
            + ((cache_write_tokens - long_ttl_written) / 1_000_000) * cache_write_price
        )

        total_cost = input_cost + output_cost + cache_read_cost + cache_write_cost

        breakdown = CostBreakdown(
            inputCost=input_cost,
            outputCost=output_cost,
            cacheReadCost=cache_read_cost,
            cacheWriteCost=cache_write_cost,
            totalCost=total_cost,
            longContext=long_context,
        )

        return total_cost, breakdown

    @staticmethod
    def calculate_voice_cost(
        usage: Dict[str, int],
        pricing: Dict[str, float],
    ) -> Tuple[float, CostBreakdown]:
        """Price a speech-to-speech (Nova Sonic) session.

        Sonic bills four buckets — speech in/out and text in/out — and the
        speech rates are roughly 10x the text ones ($3.00 / $12.00 against
        $0.32 / $2.65 per MTok in us-west-2, Price List API 2026-09-30). The
        model's ``usageEvent`` carries the split under ``details.total``;
        ``VoiceAgent`` surfaces it here as ``speechInputTokens`` /
        ``textInputTokens`` / ``speechOutputTokens`` / ``textOutputTokens``.

        When the split is missing (an older Strands that only forwards
        the totals, or a session that ended before the first usage event), the
        totals are priced **at the speech rates**. That over-counts text
        tokens rather than under-counting speech ones — a session that was
        mostly listening and talking is priced about right, and one that was
        mostly text history is priced high, which is the safe direction for a
        quota. Never falls back to the text rates: that would be the $0-ish
        bill this method exists to replace.

        ``pricing`` is the ``get_model_pricing`` dict: ``inputPricePerMtok`` /
        ``outputPricePerMtok`` are the TEXT rates on a speech model, and
        ``speechInputPricePerMtok`` / ``speechOutputPricePerMtok`` the speech
        ones. A catalog row without the speech rates prices speech tokens at
        the text rates — better than nothing, and ``UnmeteredModelCall`` no
        longer fires, so the fix is to fill the row in, not to guess here.
        """
        text_in_price = pricing.get("inputPricePerMtok") or 0.0
        text_out_price = pricing.get("outputPricePerMtok") or 0.0
        speech_in_price = pricing.get("speechInputPricePerMtok")
        speech_out_price = pricing.get("speechOutputPricePerMtok")
        if speech_in_price is None:
            speech_in_price = text_in_price
        if speech_out_price is None:
            speech_out_price = text_out_price

        total_in = usage.get("inputTokens") or 0
        total_out = usage.get("outputTokens") or 0
        has_split = any(
            usage.get(k) is not None
            for k in ("speechInputTokens", "textInputTokens", "speechOutputTokens", "textOutputTokens")
        )
        if has_split:
            speech_in = usage.get("speechInputTokens") or 0
            text_in = usage.get("textInputTokens") or 0
            speech_out = usage.get("speechOutputTokens") or 0
            text_out = usage.get("textOutputTokens") or 0
            # The totals are authoritative; a split that does not add up to
            # them (a usage event missing one bucket) puts the remainder in
            # the speech bucket, for the same reason as the no-split case.
            speech_in += max(0, total_in - speech_in - text_in)
            speech_out += max(0, total_out - speech_out - text_out)
        else:
            speech_in, text_in = total_in, 0
            speech_out, text_out = total_out, 0

        input_cost = (speech_in / 1_000_000) * speech_in_price + (text_in / 1_000_000) * text_in_price
        output_cost = (speech_out / 1_000_000) * speech_out_price + (text_out / 1_000_000) * text_out_price
        total_cost = input_cost + output_cost

        breakdown = CostBreakdown(
            inputCost=input_cost,
            outputCost=output_cost,
            cacheReadCost=0.0,
            cacheWriteCost=0.0,
            totalCost=total_cost,
        )
        return total_cost, breakdown

    @staticmethod
    def calculate_cache_savings(
        cache_read_tokens: int,
        input_price: float,
        cache_read_price: float
    ) -> float:
        """
        Calculate cost savings from cache hits

        Without cache, these tokens would have been charged at input_price.
        With cache, they're charged at cache_read_price.

        Args:
            cache_read_tokens: Number of tokens read from cache
            input_price: Standard input price per million tokens
            cache_read_price: Cache read price per million tokens

        Returns:
            Cost savings in USD

        Example:
            ```python
            # 200 tokens read from cache
            # Standard: $3.00/M, Cache: $0.30/M
            savings = CostCalculator.calculate_cache_savings(200, 3.0, 0.30)
            # savings = 0.00054 (200/1M * (3.0 - 0.30))
            ```
        """
        # Handle None or zero values safely
        if not cache_read_tokens or cache_read_tokens == 0:
            return 0.0

        # Default None prices to 0 to prevent TypeError
        input_price = input_price or 0.0
        cache_read_price = cache_read_price or 0.0

        standard_cost = (cache_read_tokens / 1_000_000) * input_price
        cache_cost = (cache_read_tokens / 1_000_000) * cache_read_price

        return standard_cost - cache_cost

    @staticmethod
    def validate_pricing(pricing: Dict[str, float]) -> bool:
        """
        Validate that pricing dictionary contains required fields with non-None values

        Args:
            pricing: Pricing dictionary to validate

        Returns:
            True if valid, False otherwise
        """
        required_fields = ["inputPricePerMtok", "outputPricePerMtok"]
        return all(
            field in pricing and pricing[field] is not None
            for field in required_fields
        )

    @staticmethod
    def validate_usage(usage: Dict[str, int]) -> bool:
        """
        Validate that usage dictionary contains required fields with non-None values

        Args:
            usage: Usage dictionary to validate

        Returns:
            True if valid, False otherwise
        """
        required_fields = ["inputTokens", "outputTokens"]
        return all(
            field in usage and usage[field] is not None
            for field in required_fields
        )
