"""Explicit prompt-cache controls on the bedrock-runtime Responses transport.

⛔ **This feature is OPT-IN and DEFAULT OFF.** It was built on the premise that
a breakpoint after the static prefix would turn a history change from a full
re-write into a read. Measured live, that premise was wrong: GPT-5.6's default
implicit caching appends the history delta rather than re-writing, so the
breakpoint only stops history being cached — explicit cost ~57% MORE on a
churning conversation. The mechanism works; the placement is what failed.

These tests therefore split in two: the behaviour tests opt in explicitly via
the `model` fixture, and `TestOptInFlag` pins that the DEFAULT path — what
production actually sends — is byte-identical to the stock Strands request.

The request shape asserted here is AWS's documented one for explicit prompt
caching: ``prompt_cache_breakpoint`` on a content block of a ``developer``
message, ``prompt_cache_options`` at request level, ``prompt_cache_key``
top-level. Strands emits the system prompt as the top-level ``instructions``
string, which has no content block to mark — so the override re-expresses it
as that developer message.

These drive the real model class through the real ``_format_request``; nothing
here stubs the SDK's request assembly.
"""

import pytest

from apis.shared.models.bedrock_responses import (
    EXPLICIT_CACHE_ENABLED_ENV,
    EXPLICIT_CACHE_OPTIONS,
    EXPLICIT_CACHE_TTL,
    apply_explicit_prompt_cache,
    build_bedrock_responses_model,
    build_prompt_cache_key,
    explicit_prompt_cache_enabled,
)

SYSTEM = "You are a helpful assistant with a long stable preamble."
TOOLS = [
    {
        "name": "search",
        "description": "search things",
        "inputSchema": {"json": {"type": "object", "properties": {}}},
    }
]
MESSAGES = [
    {"role": "user", "content": [{"text": "first"}]},
    {"role": "assistant", "content": [{"text": "reply"}]},
    {"role": "user", "content": [{"text": "second"}]},
]


@pytest.fixture
def explicit_on(monkeypatch):
    """Opt in. Explicit mode is DEFAULT OFF — it measured ~57% more expensive
    than the model's implicit caching on a conversation with growing history
    (see the module docstring in bedrock_responses.py)."""
    monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, "true")


@pytest.fixture
def model(explicit_on):
    return build_bedrock_responses_model("us.openai.gpt-5.6-sol", region="us-west-2")


@pytest.fixture
def default_model():
    """The model as it behaves with no opt-in — i.e. in production."""
    return build_bedrock_responses_model("us.openai.gpt-5.6-sol", region="us-west-2")


def _format(model, *, system_prompt=SYSTEM, tool_specs=TOOLS, messages=MESSAGES):
    return model._format_request(messages, tool_specs, system_prompt)


class TestBreakpointPlacement:
    def test_instructions_become_a_developer_message_carrying_the_breakpoint(self, model):
        request = _format(model)

        assert "instructions" not in request, (
            "the system prompt has to live in `input` to carry a content block"
        )
        first = request["input"][0]
        assert first["type"] == "message"
        assert first["role"] == "developer"
        assert first["content"] == [
            {
                "type": "input_text",
                "text": SYSTEM,
                "prompt_cache_breakpoint": {"mode": "explicit"},
            }
        ]

    def test_conversation_history_follows_the_breakpoint_in_order(self, model):
        request = _format(model)

        # The boundary sits after tools + system and before any history, so
        # a history change costs a read of the prefix, not a re-write.
        history = request["input"][1:]
        assert len(history) == len(MESSAGES)
        assert [m["role"] for m in history] == ["user", "assistant", "user"]

    def test_only_one_breakpoint_is_emitted(self, model):
        """The API caps breakpoints at 4; we spend exactly one, on the prefix."""
        request = _format(model)

        marked = [
            block
            for item in request["input"]
            if isinstance(item.get("content"), list)
            for block in item["content"]
            if isinstance(block, dict) and "prompt_cache_breakpoint" in block
        ]
        assert len(marked) == 1

    def test_tools_stay_top_level_and_untouched(self, model):
        request = _format(model)

        assert request["tools"][0]["name"] == "search"


class TestCacheOptions:
    def test_options_ride_extra_body(self, model):
        # `prompt_cache_options` is not a named parameter on the OpenAI SDK's
        # responses.create, so it has to travel in extra_body.
        request = _format(model)

        assert request["extra_body"]["prompt_cache_options"] == {
            "mode": "explicit",
            "ttl": EXPLICIT_CACHE_TTL,
        }

    def test_ttl_agrees_with_the_classifier_window(self):
        """The string here and the seconds the classifier uses must not drift."""
        from apis.shared.observability import OPENAI_RESPONSES_CACHE_TTL_SECONDS

        assert EXPLICIT_CACHE_TTL.endswith("m")
        assert int(EXPLICIT_CACHE_TTL[:-1]) * 60 == OPENAI_RESPONSES_CACHE_TTL_SECONDS

    def test_an_existing_extra_body_is_merged_not_clobbered(self):
        request = {
            "instructions": SYSTEM,
            "input": [],
            "extra_body": {"something_else": 1},
        }
        apply_explicit_prompt_cache(request, system_prompt=SYSTEM, tool_specs=TOOLS)

        assert request["extra_body"]["something_else"] == 1
        assert "prompt_cache_options" in request["extra_body"]

    def test_a_caller_supplied_option_wins(self):
        request = {
            "instructions": SYSTEM,
            "input": [],
            "extra_body": {"prompt_cache_options": {"mode": "implicit"}},
        }
        apply_explicit_prompt_cache(request, system_prompt=SYSTEM, tool_specs=TOOLS)

        assert request["extra_body"]["prompt_cache_options"] == {"mode": "implicit"}


class TestPromptCacheKey:
    def test_is_a_top_level_request_parameter(self, model):
        # It IS a named SDK parameter, unlike prompt_cache_options.
        request = _format(model)

        assert request["prompt_cache_key"] == build_prompt_cache_key(SYSTEM, TOOLS)

    def test_is_stable_across_turns_of_one_conversation(self, model):
        """Keyed on the static prefix only — history must not rotate it.

        A key that changed every turn would be the exact cache-busting this
        feature exists to prevent.
        """
        turn_one = _format(model, messages=MESSAGES[:1])
        turn_two = _format(model, messages=MESSAGES)

        assert turn_one["prompt_cache_key"] == turn_two["prompt_cache_key"]

    def test_rotates_when_the_system_prompt_changes(self, model):
        assert (
            _format(model)["prompt_cache_key"]
            != _format(model, system_prompt=SYSTEM + " extra")["prompt_cache_key"]
        )

    def test_rotates_when_the_tool_set_changes(self, model):
        other = [dict(TOOLS[0], name="different")]

        assert _format(model)["prompt_cache_key"] != _format(model, tool_specs=other)["prompt_cache_key"]

    def test_rotates_when_only_tool_order_changes(self, model):
        """Prefix matching is order-sensitive, so the key must be too."""
        two = TOOLS + [dict(TOOLS[0], name="second")]
        flipped = list(reversed(two))

        assert (
            _format(model, tool_specs=two)["prompt_cache_key"]
            != _format(model, tool_specs=flipped)["prompt_cache_key"]
        )

    def test_no_tools_is_stable_and_distinct_from_having_tools(self, model):
        none_key = _format(model, tool_specs=None)["prompt_cache_key"]

        assert none_key == _format(model, tool_specs=[])["prompt_cache_key"]
        assert none_key != _format(model)["prompt_cache_key"]

    def test_a_caller_supplied_key_wins(self):
        request = {"instructions": SYSTEM, "input": [], "prompt_cache_key": "mine"}
        apply_explicit_prompt_cache(request, system_prompt=SYSTEM, tool_specs=TOOLS)

        assert request["prompt_cache_key"] == "mine"


class TestNoSystemPrompt:
    """With no static prefix to bound, stay on implicit caching."""

    def test_request_is_left_untouched(self, model):
        request = _format(model, system_prompt=None)

        assert "prompt_cache_key" not in request
        assert "extra_body" not in request
        assert request["input"][0]["role"] == "user"

    def test_explicit_mode_is_not_forced_on(self, model):
        # Switching to explicit mode opts OUT of the model's default implicit
        # caching. With a badly placed boundary that is worse than not
        # switching at all, so absent a system prompt we do not switch.
        request = _format(model, system_prompt=None)

        assert "prompt_cache_options" not in (request.get("extra_body") or {})


class TestOptInFlag:
    """Default OFF, and the default path must be byte-identical to stock.

    Explicit mode measured ~57% MORE expensive than implicit on a churning
    conversation: the breakpoint after the static prefix stops history being
    cached, so uncached input grows every turn. The mechanism works; the
    placement is what failed. Nobody re-enables this without re-running
    `scripts/probe_gpt56_cache_rates.py --mode both --grow-history` and beating
    the implicit arm.
    """

    def test_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        assert explicit_prompt_cache_enabled() is False

    def test_empty_string_stays_disabled(self, monkeypatch):
        # Workflow env vars can materialize as "" — that must not opt in.
        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, "")

        assert explicit_prompt_cache_enabled() is False

    @pytest.mark.parametrize("value", ["true", "TRUE", "True"])
    def test_only_the_literal_true_enables(self, monkeypatch, value):
        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, value)

        assert explicit_prompt_cache_enabled() is True

    @pytest.mark.parametrize("value", ["false", "1", "yes", "on", "explicit"])
    def test_nothing_else_enables(self, monkeypatch, value):
        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, value)

        assert explicit_prompt_cache_enabled() is False

    def test_the_default_request_is_the_stock_shape(self, default_model, monkeypatch):
        """What production actually sends: untouched, on implicit caching."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        request = _format(default_model)

        assert request["instructions"] == SYSTEM
        assert "prompt_cache_key" not in request
        assert "extra_body" not in request
        assert request["input"][0]["role"] == "user"
        assert not any(
            "prompt_cache_breakpoint" in block
            for item in request["input"]
            if isinstance(item.get("content"), list)
            for block in item["content"]
            if isinstance(block, dict)
        )


class TestPerModelRequirement:
    """Kimi K3 needs explicit mode ALWAYS — the env flag must not reach it.

    Its model card advertises implicit caching by default. Measured clean-room
    on 2026-09-21 (dev-ai, us-west-2, unique prefix per arm, 10.5k prefix, 4
    turns) that default is a cache WRITE every turn and a read never:

        stock            read 0       write 42,008   ->  $0.17338
        full explicit    read 31,458  write 10,486   ->  $0.05401
        uncached equivalent 42,036 tok * $3.30/MTok  ->  $0.13872

    So stock costs 25% MORE than not caching at all, and explicit saves 69%.
    That is the opposite sign to the GPT-5.6 result the env flag encodes, which
    is why the decision is per model and why `false` must not switch it off.
    """

    KIMI = "us.moonshotai.kimi-k3"

    @pytest.mark.parametrize(
        "model_id", [KIMI, "global.moonshotai.kimi-k3", "in.moonshotai.kimi-k3", "moonshotai.kimi-k3"]
    )
    def test_enabled_for_every_inference_profile(self, monkeypatch, model_id):
        # Matched after the profile prefix, so every geo hits without a second entry.
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        assert explicit_prompt_cache_enabled(model_id) is True

    @pytest.mark.parametrize("value", ["", "false", "0", "no"])
    def test_the_env_flag_cannot_turn_it_off(self, monkeypatch, value):
        """A kill switch that kills the only thing making the model affordable
        is not a kill switch, it is a 25%-over-uncached regression."""
        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, value)

        assert explicit_prompt_cache_enabled(self.KIMI) is True

    def test_the_gpt_family_is_untouched_by_the_carve_out(self, monkeypatch):
        """The whole point is that this does NOT generalize off Kimi."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        assert explicit_prompt_cache_enabled("us.openai.gpt-5.6-sol") is False
        assert explicit_prompt_cache_enabled("us.openai.gpt-6-astra") is False

    def test_no_model_id_keeps_the_legacy_env_only_behaviour(self, monkeypatch):
        """Pre-2026-09-21 callers pass nothing; they must not change meaning."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)
        assert explicit_prompt_cache_enabled() is False

        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, "true")
        assert explicit_prompt_cache_enabled() is True

    def test_kimi_gets_the_controls_with_the_flag_unset(self, monkeypatch):
        """End to end through the real _format_request, in production config."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)
        model = build_bedrock_responses_model(self.KIMI, region="us-west-2")

        request = _format(model)

        # `prompt_cache_options` is the deciding variable — measured: moving the
        # prefix into a developer message WITHOUT the options changed nothing
        # ($0.17344 vs $0.17338 stock), while the options alone recovered most
        # of the saving. The breakpoint is what closes the rest of the gap.
        assert request["extra_body"]["prompt_cache_options"] == EXPLICIT_CACHE_OPTIONS
        assert "prompt_cache_key" in request
        assert "instructions" not in request
        developer = request["input"][0]
        assert developer["role"] == "developer"
        assert developer["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}

    def test_a_sibling_moonshot_model_is_not_swept_in(self, monkeypatch):
        """Only k3 was measured. k2.5 and k2-thinking were never probed here,
        and an unmeasured model inheriting this would be exactly the guess the
        rest of this file exists to prevent."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        assert explicit_prompt_cache_enabled("us.moonshotai.kimi-k2.5") is False
        assert explicit_prompt_cache_enabled("us.moonshot.kimi-k2-thinking") is False

    @pytest.mark.parametrize(
        "model_id", ["us.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3.1", "moonshotai.kimi-k3.1"]
    )
    def test_kimi_k3_1_stays_on_stock_implicit_caching(self, monkeypatch, model_id):
        """K3.1 starts with K3's id but caches the other way round.

        Measured 2026-11-15 (dev-ai, unique prefix per arm, 4 turns with
        history): stock implicit read the whole growing conversation back with
        no write ($0.03546 of input), full explicit pinned reads at the static
        prefix and billed a write on top ($0.04378, +23%). The old substring
        match on "moonshotai.kimi-k3" swept it onto the explicit path.
        """
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

        assert explicit_prompt_cache_enabled(model_id) is False

    def test_kimi_k3_1_request_carries_no_explicit_controls(self, monkeypatch):
        """End to end through the real _format_request."""
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)
        model = build_bedrock_responses_model("us.moonshotai.kimi-k3.1", region="us-west-2")

        request = _format(model)

        assert "prompt_cache_options" not in (request.get("extra_body") or {})
        assert "prompt_cache_key" not in request
        assert "instructions" in request


class TestOtherTransportsUnaffected:
    def test_mantle_responses_gets_no_explicit_controls(self, explicit_on):
        """openai.gpt-5.4 on Mantle is implicit-only — it has no breakpoints.

        Sending explicit controls there would at best be ignored and at worst
        rejected, so the Mantle builder must not inherit any of this.
        """
        from apis.shared.models.mantle import MantleApiMode, build_mantle_model

        model = build_mantle_model(
            model_id="openai.gpt-5.4",
            api_mode=MantleApiMode.RESPONSES,
            region="us-east-1",
        )
        request = model._format_request(MESSAGES, TOOLS, SYSTEM)

        assert request["instructions"] == SYSTEM
        assert "prompt_cache_key" not in request
        assert "extra_body" not in request


class TestUsageNormalizationStillApplies:
    def test_disjoint_buckets_survive_the_format_override(self, model):
        """PR-1's normalization and this override live on the same class."""
        from openai.types.responses.response_usage import ResponseUsage

        usage_obj = ResponseUsage.model_validate(
            {
                "input_tokens": 30_500,
                "input_tokens_details": {"cached_tokens": 30_000, "cache_write_tokens": 400},
                "output_tokens": 120,
                "output_tokens_details": {"reasoning_tokens": 64},
                "total_tokens": 30_620,
            }
        )
        usage = model._format_chunk({"chunk_type": "metadata", "data": usage_obj})[
            "metadata"
        ]["usage"]

        assert usage["inputTokens"] == 100
        assert usage["cacheReadInputTokens"] == 30_000
        assert usage["cacheWriteInputTokens"] == 400


class TestNoUpstreamMessageCheckpoints:
    """No OpenAI-family builder may hand Strands a ``cache_config``.

    Since strands-agents 1.64.0 (#5418), an ``OpenAIResponsesModel`` with any
    ``cache_config`` places ``prompt_cache_breakpoint`` checkpoints through the
    conversation history on models whose ``model_info`` says they take cache
    points, which GPT-5.6 does (``strategy="auto"`` is the default). That is
    the end-of-history breakpoint measured at +11.8% cost in the module
    docstring of ``bedrock_responses.py``: it re-writes the growing history
    every turn and never reads it back. Today the only thing keeping it off is
    that no builder passes a ``cache_config``, so pin that. Retiring
    ``build_prompt_cache_key`` in favour of upstream's ``apply_cache_config``
    (docs/kaizen/standing-watches.md) needs ``messages_ttl=False`` with it.
    """

    @pytest.mark.parametrize(
        "model_id", ["us.openai.gpt-5.6-sol", "global.openai.gpt-5.6-luna", "us.moonshotai.kimi-k3"]
    )
    def test_bedrock_runtime_builder_sets_no_cache_config(self, model_id):
        model = build_bedrock_responses_model(model_id, region="us-west-2")

        assert model.get_config().get("cache_config") is None

    @pytest.mark.parametrize("api_mode", ["CHAT_COMPLETIONS", "RESPONSES"])
    def test_mantle_builder_sets_no_cache_config(self, api_mode):
        from apis.shared.models.mantle import MantleApiMode, build_mantle_model

        model = build_mantle_model(
            model_id="openai.gpt-5.6-sol", api_mode=MantleApiMode[api_mode], region="us-west-2"
        )

        assert model.get_config().get("cache_config") is None

    def test_a_cache_config_would_mark_the_history(self):
        """Why the pin exists: the upstream behaviour it keeps switched off."""
        from strands.models import CacheConfig

        model = build_bedrock_responses_model("us.openai.gpt-5.6-sol", region="us-west-2")
        model.update_config(cache_config=CacheConfig(strategy="auto"))

        request = _format(model)

        marked_roles = [
            item.get("role")
            for item in request["input"]
            if isinstance(item.get("content"), list)
            and any(isinstance(b, dict) and "prompt_cache_breakpoint" in b for b in item["content"])
        ]
        assert "user" in marked_roles


class TestGpt62DeveloperMessagePlacement:
    """GPT-6.2 and 6.3 cache their system prompt only as a ``developer`` message.

    As ``instructions`` it is billed as plain input on every call while the
    history behind it caches (measured 2026-12-01: 2,754 uncached tokens a turn
    on the deployed path, ~48% of a warm turn; GPT-6.3 Astra 2026-12-13: 0 of
    7,248 cached). Moved, with no cache options, the whole prefix caches
    implicitly, as on GPT-6.1 Sol.
    """

    @pytest.fixture(autouse=True)
    def _default_env(self, monkeypatch):
        monkeypatch.delenv(EXPLICIT_CACHE_ENABLED_ENV, raising=False)

    @pytest.mark.parametrize(
        "model_id",
        [
            "us.openai.gpt-6.2-sol",
            "global.openai.gpt-6.2-sol",
            "us.openai.gpt-6.2-astra",
            "us.openai.gpt-6.3-astra",
            "global.openai.gpt-6.3-astra",
        ],
    )
    def test_the_system_prompt_leads_input_as_a_plain_developer_message(self, model_id):
        request = _format(build_bedrock_responses_model(model_id, region="us-west-2"))

        assert "instructions" not in request
        first = request["input"][0]
        assert first == {
            "type": "message",
            "role": "developer",
            "content": [{"type": "input_text", "text": SYSTEM}],
        }, "no breakpoint: implicit caching covers the system prompt and the history"
        assert "prompt_cache_options" not in (request.get("extra_body") or {})
        assert "prompt_cache_key" not in request

    def test_the_conversation_follows_unchanged(self):
        moved = _format(build_bedrock_responses_model("us.openai.gpt-6.2-sol", region="us-west-2"))
        stock = _format(build_bedrock_responses_model("us.openai.gpt-6.1-sol", region="us-west-2"))

        assert moved["input"][1:] == stock["input"]
        assert moved["tools"] == stock["tools"]

    @pytest.mark.parametrize(
        "model_id", ["us.openai.gpt-6.1-sol", "us.openai.gpt-6-sol", "us.openai.gpt-6.21-sol", "us.openai.gpt-6.31-astra"]
    )
    def test_every_other_model_keeps_instructions(self, model_id):
        request = _format(build_bedrock_responses_model(model_id, region="us-west-2"))

        assert request["instructions"] == SYSTEM

    def test_explicit_mode_still_wins_when_opted_in(self, monkeypatch):
        monkeypatch.setenv(EXPLICIT_CACHE_ENABLED_ENV, "true")

        request = _format(build_bedrock_responses_model("us.openai.gpt-6.2-sol", region="us-west-2"))

        assert request["input"][0]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}

    def test_no_system_prompt_is_untouched(self):
        request = _format(build_bedrock_responses_model("us.openai.gpt-6.2-sol", region="us-west-2"), system_prompt=None)

        assert all(item.get("role") != "developer" for item in request["input"])

    def test_the_request_is_byte_stable_between_calls(self):
        model = build_bedrock_responses_model("us.openai.gpt-6.2-sol", region="us-west-2")

        assert _format(model) == _format(model)
