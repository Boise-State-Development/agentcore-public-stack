"""
Factory for creating Strands Agent instances with multi-provider support
"""
import os
import logging
from typing import List, Optional, Any
from strands import Agent
from strands.agent.conversation_manager import SlidingWindowConversationManager
from strands.models import BedrockModel, OpenAIResponsesModel
from strands.models.openai import OpenAIModel
from strands.models.gemini import GeminiModel
from strands.tools.executors import ConcurrentToolExecutor, SequentialToolExecutor
from agents.main_agent.core.bedrock_count_tokens import CountTokensBedrockModel
from agents.main_agent.core.model_config import ModelConfig, ModelProvider
from agents.main_agent.core.retry_strategy import TransientModelRetryStrategy
from agents.main_agent.config.constants import EnvVars, Defaults
from apis.shared.models.bedrock_responses import build_bedrock_responses_model
from apis.shared.models.mantle import build_mantle_model
from apis.shared.models.stream_output import tag_partial_output
from apis.shared.errors import is_media_limit_error
from apis.shared.feature_flags import converse_document_cap_enabled
from apis.shared.files.attachment_plan import documents_as_text
from apis.shared.models.document_cap import CONVERSE_MAX_NON_PDF_DOCUMENTS, UNCAPPED, converse_document_cap
from apis.shared.models.native_pdf import no_native_pdf_input, reads_native_pdf
from apis.shared.models.text_only_input import text_only_input
from apis.shared.models.usage_normalization import usage_normalized

logger = logging.getLogger(__name__)

# Models whose client is an AsyncOpenAI built from ``client_args`` per request,
# so ``max_retries`` there controls the transport layer.
_OPENAI_FAMILY_MODELS = (OpenAIModel, OpenAIResponsesModel)


class MediaLimitAwareConversationManager(SlidingWindowConversationManager):
    """``SlidingWindowConversationManager`` that never trims history for a media-count limit.

    strands-agents 1.70.0 (harness-sdk #6959) reports Bedrock's "too many images
    and documents" family as a ``ContextWindowOverflowException``, so the stock
    recovery would blank the oldest tool result, then drop the oldest turns, and
    retry until the error cleared. That loses conversation silently, re-writes
    the cached prefix on every retry, moves the list our compaction checkpoint
    is expressed in, and cannot help when the media is in the newest message.
    Such an error is re-raised untouched instead, so it reaches the user as a
    ``stream_error`` (``media_limit_message``), as it did before 1.70.0. Every
    other overflow keeps the stock recovery.

    Its persisted state keeps the parent's name. ``restore_from_session``
    refuses a state whose ``__name__`` is not the class's own, and every
    existing session row says ``SlidingWindowConversationManager``.
    """

    _STATE_NAME = SlidingWindowConversationManager.__name__

    def get_state(self) -> dict[str, Any]:
        state = super().get_state()
        state["__name__"] = self._STATE_NAME
        return state

    def restore_from_session(self, state: dict[str, Any]) -> Optional[list]:
        if state.get("__name__") == self._STATE_NAME:
            state = {**state, "__name__": type(self).__name__}
        return super().restore_from_session(state)

    def reduce_context(self, agent: Agent, e: Optional[Exception] = None, **kwargs: Any) -> None:
        if e is not None and is_media_limit_error(str(e).lower()):
            logger.warning("Media-count limit reported as context overflow; not trimming history")
            raise e
        super().reduce_context(agent, e=e, **kwargs)


class AgentFactory:
    """Factory for creating configured Strands Agent instances with multi-provider support"""

    @staticmethod
    def _project_model_history(model: Any, model_config: ModelConfig, provider: ModelProvider) -> Any:
        """Install the per-call history projections the model needs, in order.

        The order is part of the contract: the documents-as-text projection is
        installed last, so it runs first and renders a document as text before
        the text-only projection would replace it with a note.
        """
        # A text-only model rejects the whole request over one image or
        # document block, and history can carry them from a turn that ran on
        # a vision model. Projected per call, never in place: the message list
        # is shared with every other agent serving this session.
        if model_config.text_only:
            model = text_only_input(model)
        elif not reads_native_pdf(model_config.model_id):
            # A model that reads images but refuses PDFs (the GPT-6.2 family)
            # rejects the whole request over one PDF block a warm session
            # carried from another model. Same per-call projection: the PDF
            # becomes a one-line note, images and other documents are kept.
            model = no_native_pdf_input(model)

        # Converse rejects a request with more than five non-PDF documents in
        # it, history and tool results included. The composer caps a message
        # at five, not a conversation, so a later turn's attachments can tip a
        # warm session over. Same per-call projection: past the fifth, a
        # document is sent as its text (apis/shared/models/document_cap.py).
        # When the planner's profile says so (CONVERSE_DOCUMENTS_AS_TEXT_ENABLED
        # in the legacy profile, always in the token profile) every non-PDF
        # document it can render goes as text, not only the overflow.
        if provider == ModelProvider.BEDROCK:
            capped = converse_document_cap_enabled()
            as_text = documents_as_text()
            if capped or as_text:
                model = converse_document_cap(
                    model,
                    limit=CONVERSE_MAX_NON_PDF_DOCUMENTS if capped else UNCAPPED,
                    as_text=as_text,
                )
        else:
            # Every other provider is an OpenAI-shaped or Gemini Strands model
            # (OpenAIModel, OpenAIResponsesModel, GeminiModel). Strands formats
            # a document block for them as a base64 file part whose MIME type
            # comes from `mimetypes` on the format: docx has no entry there, so
            # it goes as application/octet-stream, and Chat Completions' file
            # part reads PDFs only. Text is the one shape all of them accept,
            # so every non-PDF document they get is sent as its text, the
            # projection's documents-as-text mode. There is no five-document
            # limit off Converse, so nothing is capped. PDFs and images keep
            # their native parts, which each of these formatters maps (Strands
            # 1.63.0: `image_url`, `input_image`, `inline_data`).
            model = converse_document_cap(model, limit=UNCAPPED, as_text=True)
        return model

    @staticmethod
    def _create_bedrock_model(model_config: ModelConfig) -> BedrockModel:
        """
        Create a BedrockModel instance

        Args:
            model_config: Model configuration

        Returns:
            BedrockModel: Configured Bedrock model (a ``CountTokensBedrockModel``
            so native CountTokens works for inference-profile model ids).
        """
        bedrock_config = model_config.to_bedrock_config()
        # Strands awaits count_tokens before every model call; keep that local.
        # Native counts are taken off the critical path by the
        # context-attribution hook (native_count_tokens in a background task).
        return CountTokensBedrockModel(native_projection=False, **bedrock_config)

    @staticmethod
    def _create_openai_model(model_config: ModelConfig) -> OpenAIModel:
        """
        Create an OpenAIModel instance

        Args:
            model_config: Model configuration

        Returns:
            OpenAIModel: Configured OpenAI model

        Raises:
            ValueError: If OPENAI_API_KEY environment variable is not set
        """
        api_key = os.getenv(EnvVars.OPENAI_API_KEY)
        if not api_key:
            raise ValueError(
                f"{EnvVars.OPENAI_API_KEY} environment variable is required for OpenAI models. "
                "Please set it in your .env file."
            )

        openai_config = model_config.to_openai_config()
        client_args = {"api_key": api_key}

        logger.info(f"Creating OpenAI model with model_id={model_config.model_id}")
        # Wrapped for Bedrock-Converse token-bucket semantics — OpenAI's
        # `input_tokens` is inclusive of the cache buckets, which our cost and
        # context-size math treats as disjoint. See
        # apis/shared/models/usage_normalization.py.
        return usage_normalized(OpenAIModel)(client_args=client_args, **openai_config)

    @staticmethod
    def _create_mantle_model(model_config: ModelConfig):
        """
        Create a Strands OpenAI-compatible model pointed at Bedrock Mantle

        Mantle is AWS's OpenAI-compatible inference surface for Bedrock-hosted
        models. Strands' ``bedrock_mantle_config`` owns the wire details: it
        mints the short-term bearer token (via aws-bedrock-token-generator,
        requires `bedrock-mantle:CallWithBearerToken`) on demand and derives the
        regional base URL plus the model-family base path
        (`openai.gpt-5.*` -> /openai/v1, everything else -> /v1).

        The model's declared API surface picks the class: Chat Completions
        (``OpenAIModel``) or the Responses API (``OpenAIResponsesModel``) — some
        Mantle models (e.g. `openai.gpt-5.x`) only serve Responses and reject
        Chat Completions.

        ``mantle_region`` optionally pins inference to the region hosting the
        model (e.g. us-east-1) independent of the app's region; it drives both
        the Mantle endpoint and the region the bearer token is signed for.

        Args:
            model_config: Model configuration

        Returns:
            OpenAIModel | OpenAIResponsesModel: Configured model targeting Mantle
        """
        # region resolves from (in order) the model override, then AWS_REGION;
        # None lets Strands fall back to the boto session / standard chain.
        region = model_config.mantle_region or os.getenv(EnvVars.AWS_REGION)
        mantle_config = model_config.to_mantle_config()
        logger.info(
            f"Creating Bedrock Mantle model (api={model_config.mantle_api_mode.value}) "
            f"with model_id={model_config.model_id} "
            f"region={region or '<agent default>'}"
        )
        # Shared builder — also used by the API-key /chat/api-converse handler
        # (apis/app_api) so the Mantle model construction is never forked.
        return build_mantle_model(
            model_id=mantle_config["model_id"],
            api_mode=model_config.mantle_api_mode,
            region=region,
            params=mantle_config.get("params"),
        )

    @staticmethod
    def _create_bedrock_responses_model(model_config: ModelConfig):
        """
        Create an OpenAI Responses model on the bedrock-runtime endpoint

        The only Bedrock path that serves prompt caching for GPT-5.6. Same
        OpenAI wire protocol as Mantle, different host and model-id shape
        (cross-Region inference profiles).

        Args:
            model_config: Model configuration

        Returns:
            OpenAIResponsesModel: Configured model targeting bedrock-runtime

        Raises:
            ValueError: If no AWS region can be resolved for the endpoint
        """
        # Same precedence as the Mantle path: model override, then AWS_REGION.
        # Unlike Mantle, an unresolvable region raises rather than defaulting —
        # the builder owns that, so both the URL and the token signature stay
        # on one value.
        region = model_config.mantle_region or os.getenv(EnvVars.AWS_REGION)
        responses_config = model_config.to_bedrock_responses_config()
        logger.info(
            f"Creating bedrock-runtime Responses model "
            f"with model_id={model_config.model_id} "
            f"region={region or '<agent default>'}"
        )
        # Shared builder — also used by the API-key /chat/api-converse handler
        # (apis/app_api) so the transport construction is never forked.
        return build_bedrock_responses_model(
            model_id=responses_config["model_id"],
            region=region,
            params=responses_config.get("params"),
        )

    @staticmethod
    def _create_gemini_model(model_config: ModelConfig) -> GeminiModel:
        """
        Create a GeminiModel instance

        Args:
            model_config: Model configuration

        Returns:
            GeminiModel: Configured Gemini model

        Raises:
            ValueError: If GOOGLE_GEMINI_API_KEY environment variable is not set
        """
        api_key = os.getenv(EnvVars.GOOGLE_GEMINI_API_KEY)
        if not api_key:
            raise ValueError(
                f"{EnvVars.GOOGLE_GEMINI_API_KEY} environment variable is required for Gemini models. "
                "Please set it in your .env file."
            )

        gemini_config = model_config.to_gemini_config()
        client_args = {"api_key": api_key}

        logger.info(f"Creating Gemini model with model_id={model_config.model_id}")
        # Wrapped for Bedrock-Converse token-bucket semantics — Gemini's
        # `prompt_token_count` includes the cached tokens, which Strands also
        # reports as `cacheReadInputTokens`. Unwrapped, every cached token is
        # priced twice. See apis/shared/models/usage_normalization.py.
        return usage_normalized(GeminiModel)(client_args=client_args, **gemini_config)

    @staticmethod
    def create_agent(
        model_config: ModelConfig,
        system_prompt: str,
        tools: List[Any],
        session_manager: Any,
        hooks: Optional[List[Any]] = None,
        plugins: Optional[List[Any]] = None,
        memory_context: Optional[str] = None,
    ) -> Agent:
        """
        Create a Strands Agent instance with the appropriate model provider

        Args:
            model_config: Model configuration
            system_prompt: System prompt text
            tools: List of tools (local tools and/or MCP clients)
            session_manager: Session manager instance
            hooks: Optional list of agent hooks
            plugins: Optional list of Strands plugins (e.g. AgentSkills). A
                plugin auto-registers its hooks and tools with the agent, so
                this is how skills disclosure is wired (Skills v2).
            memory_context: Optional rendered Memory-Space block. Sent after
                the system prompt, behind a cache point of its own when the
                model supports cache points (see below).

        Returns:
            Agent: Configured Strands Agent instance

        Raises:
            ValueError: If provider is unsupported or API keys are missing
        """
        # Detect provider
        provider = model_config.get_provider()
        logger.info(f"Creating agent with provider={provider.value}, model_id={model_config.model_id}")

        # Create appropriate model based on provider
        if provider == ModelProvider.BEDROCK:
            model = AgentFactory._create_bedrock_model(model_config)
        elif provider == ModelProvider.OPENAI:
            model = AgentFactory._create_openai_model(model_config)
        elif provider == ModelProvider.MANTLE:
            model = AgentFactory._create_mantle_model(model_config)
        elif provider == ModelProvider.BEDROCK_RESPONSES:
            model = AgentFactory._create_bedrock_responses_model(model_config)
        elif provider == ModelProvider.GEMINI:
            model = AgentFactory._create_gemini_model(model_config)
        else:
            raise ValueError(f"Unsupported model provider: {provider}")

        model = AgentFactory._project_model_history(model, model_config, provider)

        # Reasoning blocks a model would reject are dropped by Strands itself
        # since 1.61.1 (#5166), in `BedrockModel._format_bedrock_messages` via
        # `_rejects_reasoning_block`. We carried the same projection locally
        # from 29b05de1; upstream's covers more (the Claude -> GPT/Nova/Llama
        # direction too) and runs for every Bedrock model, so ours was removed.

        retry_strategy = AgentFactory._build_retry_strategy(model_config, model)

        # Bedrock prompt caching: give the system prompt its own cachePoint by
        # passing it as a SystemContentBlock list with a trailing cachePoint
        # (the cache_prompt model-config key is deprecated). Together with the
        # tools cachePoint (CacheConfig(tools_ttl=...) in to_bedrock_config;
        # the model-level cache_tools key it replaces is deprecated as of
        # strands-agents 1.55.0) this keeps the stable system+tools prefix
        # readable from cache even when the auto-placed message-level cache
        # point misses — see the cachePoint budget comment in
        # ModelConfig.to_bedrock_config.
        #
        # INVARIANT, established on strands-agents 1.55.0 and still true on
        # 1.63.0: this hand-placed system cachePoint is honored, never
        # doubled. Upstream does place a system cachePoint of its own —
        # _should_cache_system(), with CacheConfig.system_prompt_ttl defaulting
        # to True — but it arms on two conditions that together can never catch
        # a block list this branch skipped. (1) It returns early unless
        # _cache_strategy == "anthropic". Since 1.63.0 that reads
        # model_info.json's prompt_caching rather than a "claude"/"anthropic"
        # name test, but it agrees with bedrock_cache_points_supported() on
        # every id we run (test_strands_model_info_defaults.py pins this), so
        # on any model where upstream would place one, the list below already
        # carries ours. (2) Its final
        # guard is `not any("cachePoint" in block for block in system_blocks)`,
        # which sees that block and stands down. Upstream's own CacheConfig
        # docstring says the same thing ("A hand-placed system cache point is
        # honored rather than doubled"). The older claim that auto strategy
        # "strips only message-level cachePoints, never system ones" was a
        # 1.51-era fact and is NOT the reason this is safe — do not restore it.
        #
        # Measured on 1.55.0 (2026-09-11) rather than read off the source:
        # formatting a request with this block present yields exactly ONE
        # system cachePoint, and with it absent upstream injects exactly one
        # of its own. test_bedrock_golden_requests.py now pins the whole
        # formatted request, so a bump that breaks this fails CI. The same probe shows the converse, which is why the
        # bedrock_cache_points_supported() gate below cannot be dropped —
        # on a NON-Anthropic model this block is passed through untouched and
        # Bedrock rejects the call with AccessDeniedException.
        #
        # PR-5 (thresholds spec §3.6): the point is placed TTL-less on purpose.
        # With AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL=1h, ModelConfig sets
        # CacheConfig(system_prompt_ttl="1h", tools_ttl="1h") and upstream's
        # _apply_system_cache_ttl rewrites THIS point's ttl ("an explicit
        # system_prompt_ttl string is honored as written"); the tools point
        # gets its own. Flag unset → no ttl key anywhere → today's bytes.
        #
        # RE-VERIFY BEFORE ANY BUMP PAST 1.55.0. This is a statement about
        # upstream internals and it has already rotted once. Re-check
        # _should_cache_system's guard, CacheConfig.system_prompt_ttl's
        # default, and that tools_ttl=True still emits a bare
        # {"cachePoint": {"type": "default"}} while cache_config.ttl is unset —
        # the tools point is the tail of the cached prefix, so a stray ttl key
        # there is a fleet-wide prefix re-write.
        #
        # Agent.system_prompt remains the plain string (split_system_prompt
        # concatenates the text blocks), so hashing/attribution/voice consumers
        # are unaffected.
        #
        # Shared Projects 2.2: a bound Memory-Space block gets the FOURTH and
        # last cache point (tools, system, memory, auto message = Bedrock's
        # maximum of 4). The system point stays exactly where it was, so the
        # static prefix (tools + platform floor + instructions) is still read
        # from cache when members edit memory; only the memory block and what
        # follows are rewritten. Turns without memory send today's bytes. With
        # AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL=1h upstream gives BOTH
        # TTL-less system points the same 1h, which keeps the non-increasing
        # TTL order Bedrock requires. Skills XML is appended by the plugin
        # after the last block, as it always was.
        agent_system_prompt: Any = system_prompt
        if system_prompt and model_config.bedrock_cache_points_supported():
            agent_system_prompt = [
                {"text": system_prompt},
                {"cachePoint": {"type": "default"}},
            ]
            if memory_context:
                agent_system_prompt += [
                    {"text": memory_context},
                    {"cachePoint": {"type": "default"}},
                ]
        elif memory_context:
            agent_system_prompt = f"{system_prompt}\n\n{memory_context}" if system_prompt else memory_context

        # Tool executor. Sequential by default: every call in a batch runs one
        # after another, as it always has (the original reason, NovaAct's
        # Playwright driver failing on concurrent browser operations, is gone
        # with NovaAct). While CONCURRENT_TOOL_EXECUTION_ENABLED is on, the
        # batch runs concurrently and ToolConcurrencyPlugin serializes every
        # call that is not known to be read-only behind one lock per agent
        # (core/tool_concurrency.py). Prepended so its middleware is the
        # outermost ExecuteToolStage layer: the lock spans the whole chain,
        # MCP elicitation's pause-and-replay included. A deployment constant,
        # so no agent-cache key element.
        from apis.shared.feature_flags import concurrent_tool_execution_enabled

        if concurrent_tool_execution_enabled():
            from agents.main_agent.core.tool_concurrency import ToolConcurrencyPlugin

            tool_executor: Any = ConcurrentToolExecutor()
            plugins = [ToolConcurrencyPlugin(), *(plugins or [])]
        else:
            tool_executor = SequentialToolExecutor()

        # Create agent with session manager, hooks, and system prompt
        #
        # callback_handler=None is load-bearing. Left unset, Strands installs
        # PrintingCallbackHandler, which print()s every streamed text delta to
        # stdout with end="". The runtime ships stdout to CloudWatch, so that
        # put user conversation content in the logs and glued unterminated text
        # onto the front of EMF lines. Nothing here consumes callback events:
        # the stream processor reads agent.stream_async() directly.
        #
        # sort_tools=True sends toolConfig in name order, on every request and
        # on every reader of the registry (count tokens, the prefix
        # fingerprint, context attribution, the handoff brief), so all of them
        # see the order the model saw. toolConfig is the first segment of the
        # cached prefix, and registration order let an MCP server's
        # tools/list order reach it. With a sort, no server, builder or
        # registration change can reorder it; only adding or removing a tool
        # changes it.
        agent = Agent(
            model=model,
            system_prompt=agent_system_prompt,
            tools=tools,
            tool_executor=tool_executor,
            session_manager=session_manager,
            conversation_manager=AgentFactory.build_conversation_manager(),
            hooks=hooks if hooks else None,
            plugins=plugins if plugins else None,
            retry_strategy=retry_strategy,
            callback_handler=None,
            sort_tools=True,
        )

        return agent

    @staticmethod
    def _build_retry_strategy(
        model_config: ModelConfig, model: Any
    ) -> Optional[TransientModelRetryStrategy]:
        """Return the agent's retry strategy and hold the transport to one attempt.

        A ``None`` return is not "use the default": Strands reads it as
        retries OFF. Every provider but Bedrock used to get ``None``, and
        GPT-6's transient faults reached users as "Agent force-stopped" on
        the first attempt.

        The strategy is the only retry layer. Bedrock's botocore config
        already carries one attempt (``to_bedrock_config``); the OpenAI client
        is set to ``max_retries=0`` here; Gemini's client never retries unless
        configured to. Every model's stream is tagged so a failure after
        visible output is never retried.
        """
        retry_config = model_config.retry_config
        if not retry_config:
            return None

        tag_partial_output(model)
        if isinstance(model, _OPENAI_FAMILY_MODELS):
            # A fresh dict, not an in-place edit: a builder's client_args must
            # not leak this setting to its other callers (api-converse).
            model.client_args = {**model.client_args, "max_retries": 0}

        logger.info(
            f"Configured retry strategy: transport=1 attempt, sdk={retry_config.sdk_max_attempts} attempts "
            f"({retry_config.sdk_initial_delay}s-{retry_config.sdk_max_delay}s backoff), "
            f"strategy=TransientModelRetryStrategy"
        )
        return TransientModelRetryStrategy(
            max_attempts=retry_config.sdk_max_attempts,
            initial_delay=retry_config.sdk_initial_delay,
            max_delay=retry_config.sdk_max_delay,
        )

    @staticmethod
    def build_conversation_manager() -> SlidingWindowConversationManager:
        """The Strands conversation manager for the chat agent.

        Left unset, Strands installs ``SlidingWindowConversationManager()`` with
        a **40-message** window and runs it after every event-loop cycle. Past
        40 messages that slides the front of ``agent.messages`` every turn,
        which (a) re-writes the whole cached prefix each turn — the 2026-09-15
        prod cost audit saw fingerprint ``messageCount`` pinned at 39–41 with
        every turn reading only tools+system — and (b) moves the list our
        compaction checkpoint is expressed in (spiral-spec D3, ANCHOR_MISMATCH
        on 14 of 20 audited sessions). History size is ``TurnBasedSessionManager``'s
        job (docs/specs/compaction-model-relative-thresholds.md), so the window
        is set large enough never to trim on its own. The manager is kept
        (rather than ``NullConversationManager``) because its ``reduce_context``
        is the only ``ContextWindowOverflowException`` recovery in the stack,
        and that path does not depend on the window size.

        ``AGENTCORE_CONVERSATION_WINDOW_MESSAGES=40`` restores the SDK default.
        """
        raw = os.environ.get(EnvVars.CONVERSATION_WINDOW_MESSAGES, "").strip()
        try:
            window = int(raw) if raw else Defaults.CONVERSATION_WINDOW_MESSAGES
        except ValueError:
            window = Defaults.CONVERSATION_WINDOW_MESSAGES
        window = max(2, window)
        return MediaLimitAwareConversationManager(window_size=window, should_truncate_results=True)
