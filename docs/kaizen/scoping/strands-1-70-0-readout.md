# Strands 1.69.0 → 1.70.0 readout
> Reviewed 2026-12-18 with the `strands-release-review` skill, during the scheduled `kaizen-research` run (unattended). Pin: 1.69.0 (`backend/pyproject.toml:77`, merged in #2749 on 12-12). Releases in range: python/v1.70.0 (2026-12-15).
> Wheels: sha256 verified from PyPI. Python files changed: 120 (5 new: `retry/`, `types/_mime.py`, `vended_tools/programmatic_tool_caller/`, `tools/structured_output/_structured_output_tool.py`, `bidi/_async/_lock.py`). Requires-Dist: `watchdog <8` (was <7), and in extras only `litellm <1.114`, `cedar-policy-mcp-schema-generator==0.8.0`, `moto <5.2.7` (dev), and a new `pydantic-monty` for the `programmatic-tool-caller` extra. Neither `mcp` nor `anthropic` moved, so `tests/supply_chain/test_strands_agentcore_pairing.py` is unaffected.

## Verdict
**Bump to 1.70.0 with one test-only gate.** The prompt-cache tests (golden requests, cache points, tool order) pass on both wheels with the same 40 results, so Bedrock Claude requests are byte-identical. The only failure in the 266 tests run against the new wheel is two retry tests that call `ModelRetryStrategy._calculate_delay`, which moved into `strands.retry`. The delay schedule itself is unchanged (4, 8, 16, 32, 64, 128 s on both). The release carries one Subtract: our GPT-6.3 Astra developer-message shim. It also ships the first `strands/multiagent/` changes since 1.63, and it deprecates two classes we build on (`SlidingWindowConversationManager`, `ContextOffloader`) ahead of v2.0.0.

## Prompt-cache impact
- **Bedrock Claude (measured):** none. `test_bedrock_golden_requests.py`, `test_bedrock_cache_points.py` and `tests/apis/inference_api/test_tool_config_order.py` gave 40 passed on 1.69.0 and 40 passed on 1.70.0, with the 1.70.0 module confirmed loaded. #7171 ("cache tool definitions by default under CacheConfig") is inert because we always pass `tools_ttl` explicitly (`agents/main_agent/core/model_config.py:757`), so `defaults_tools_point` returns False. #6917's new limit of four cache points drops nothing, because we never place more than four.
- **Bedrock strict side calls (`record_checklist`, `document_extract`), reasoned and tested:** #5504/#4391 change the strict-schema transform only for `oneOf`, schema-valued `additionalProperties` and union object types. The 229 extraction and checklist tests pass on both wheels.
- **OpenAI Responses on bedrock-runtime (reasoned):** GPT-6.3 Astra's `systemPromptPlacement: "message"` now comes from upstream (#7054). Our shim already sent the system prompt as a `developer` message, so the wire request should stay the same. The bump PR confirms that with the existing shim tests before deleting the shim. GPT-6 / 6.1 are unchanged, because #7066 (family pattern) is still open.
- **Nova / others, Mantle, Gemini (reasoned):** no request change on a path we run. No curated row is a Nova chat model. Gemini #6202 applies only when `gemini_tools` is set.
- **Deploy cost:** no deliberate prefix rewrite expected.

## Changes
| # | Upstream | Verdict | Where it lands for us | Why |
|---|---|---|---|---|
| 1 | #4960 pluggable backoff; `ModelRetryStrategy` moves to `strands.retry` | **Gate** | `tests/agents/main_agent/core/test_retry_strategy.py:137`, `:245` | Two tests call the removed private method `_calculate_delay`. Rewrite them to compare `strategy._backoff.next_delay(BackoffContext(attempt=i+1, elapsed=0))`, or the public schedule. The default schedule is identical and jitter-free (`jitter="none"`), so `TransientModelRetryStrategy` (`agents/main_agent/core/retry_strategy.py:176`) needs no code change. `model_retry`'s `delaySeconds` is unchanged |
| 2 | #6959 media-limit errors treated as context overflow | **Gate** (carried from the 12-11 research) | `agents/main_agent/core/agent_factory.py:485–510` | `SlidingWindowConversationManager.reduce_context` is our only `ContextWindowOverflowException` recovery. A Bedrock "too many images and documents" error now trims history and retries instead of surfacing. That rewrites the cached prefix, and a turn with too many attachments gets silently shortened. The bump PR either accepts this with a test showing what the user sees, or maps the media-limit message back to a `stream_error` |
| 3 | #7054 GPT-6.3 Astra model info (`systemPromptPlacement: "message"`) | **Subtract** | `apis/shared/models/bedrock_responses.py:316` `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` | This is the retire condition written in the shim's own comment, and standing watch 2a's row. On 1.70.0 the shim is a no-op for 6.2 and 6.3. Delete it, and keep `test_every_other_model_keeps_instructions` |
| 4 | #7158 retry without the encrypted-reasoning `include` a model rejects | Adopt | GPT rows on `apiMode: 'responses'` (`bedrock_responses.py`) | A safety net under #6604, whose Gate 1 dev probe passed 12-13 |
| 5 | #6825 key the `drop_block` latch on the stale thinking blocks, not the model instance | Adopt | 5.5 thinking dict with `drop_block` (`model_config.py`) | The latch no longer sticks to a cached `BedrockModel` after the stale blocks leave history |
| 6 | #4340, #5012 persist completed tool results after hook errors or a cancelled batch | Adopt | Stop mid-batch (`stream_coordinator.py`); `ConcurrentToolExecutor` with `CONCURRENT_TOOL_EXECUTION_ENABLED` | Finished results stay paired with their `toolUse` instead of being lost on Stop |
| 7 | #6719 keep refused partial output out of history; #4689 `refusal` / `model_context_window_exceeded` stop reasons | Adopt | `stream_coordinator.py`; `apis/app_api/v1/openai_translate.py:67` already maps the second | A refused partial answer no longer enters the cacheable history |
| 8 | #5669 strip blank keys from `toolUse.input` before Converse replay | Adopt | every restored history (`TurnBasedSessionManager`) | It changes bytes only for a history Bedrock would already reject with a `ValidationException` |
| 9 | #5486 fall back to unary Converse when streaming rejects tool use | Adopt | `CountTokensBedrockModel` | Only for a model that refuses streamed tool use. No curated Bedrock row does today |
| 10 | #6847 deprecate conversation managers and `ContextOffloader`; #4797 deprecate `RepositorySessionManager` | Inert now (warnings), migration before v2.0.0 | `agent_factory.py:8`, `:510`; `apis/app_api/shares/service.py:632`; `core/tool_result_offload.py:118,208`; `TurnBasedSessionManager(AgentCoreMemorySessionManager)` at `session/turn_based_session_manager.py:237` | `@deprecated` raises a `DeprecationWarning`, which Python hides outside `__main__`. The `RepositorySessionManager` warning fires only for the base class itself (`if self.__class__ is RepositorySessionManager`). Removal is v2.0.0. The session half is `bedrock-agentcore`'s migration, not ours. The context half is ours: `context_manager={"strategies": ["overflow_protection", "large_tool_offloading"]}`, scoped separately |
| 11 | #7171 tools cached by default under `CacheConfig` | Inert | `model_config.py:754–757` | We pass `tools_ttl` (True, a TTL string, or False) on every Bedrock config |
| 12 | #6917 / #6890 drop the earliest cache points over four; keep TTL order | Inert | `model_config.py:680–757` | Golden test unchanged; we place at most tools + system + auto |
| 13 | #4395 default read timeout when `boto_client_config` omits it | Inert | `model_config.py:767` | We pass `read_timeout` (600) |
| 14 | #6999 `cancel()` is a no-op when idle | Inert | `stream_coordinator.py:253` | We cancel through `cancel_signal`, never `agent.cancel()` |
| 15 | #6483 reject `toolUse` blocks in user-role messages | Inert | `session/hooks/steering.py` | Steering appends text blocks, and client tools return `toolResult` |
| 16 | #6962 stream-event fields win over same-named `invocation_state` keys | Inert (grep only) | `stream_coordinator.py` | No key we set matches an event field name in a grep. Not checked exhaustively |
| 17 | #6107 exclude `*args` / `**kwargs` from `@tool` schemas | Inert | `agents/main_agent/tools/`, `agents/builtin_tools/` | No `@tool` function takes them |
| 18 | #5504, #4391 strict-schema transform fixes | Inert (tested) | `apis/shared/extraction/extractor.py:174`, `checklist.py` | 229 extraction and checklist tests pass on both wheels |
| 19 | #6438 map Bedrock throttling and connection errors to SDK error types | Inert, possible later Subtract | `retry_strategy.py:109–147` (`is_transient_bedrock_fault`) | Our predicate is a superset. Whether upstream now covers enough of it to shrink is not checked |
| 20 | #5476, #6922, #4423, #4307, #6417, #6820 (multi-agent) | Inert | no `strands.multiagent` or `vended_tools` import in `backend/src` | See Unlocks and the research doc's 2b section |

Dropped as TypeScript-, Rust- or site-only, given no verdict: #7205, #6711, #6831, #7168, #7050, #6924, #6899, #7007, #7064 (Rust half), #6845, #6844, #6843, #6703, #6873, #6874, #6875, #6881, #7015, the `fix(site)` items, plus providers we don't run (Mistral, llama.cpp, Ollama, Writer, SageMaker, LiteLLM).

## Unlocks
| Upstream | Unlocks | Lands on | Costs speed / quality / cost | Next step |
|---|---|---|---|---|
| #2338 `BedrockModel(request_metadata=…)` | Tag every Converse call with deployment-safe keys (`callKind`, Agent id, workflow run) that appear in Bedrock invocation logs and, with this week's AWS Cost Categories support for Bedrock, reconcile the AWS bill per Agent or `callKind` against our `C#` ledger | `model_config.py` `to_bedrock_config`; `apis/shared/costs/` | None to the prompt: `requestMetadata` is outside the cached prefix. A few bytes per request. Keys must never carry user or session ids (public-repo rule; invocation logs may be shared) | Scoping item (research Top 5) |
| #4266 `BeforeModelCallEvent` can raise an interrupt | Pause *before* a model call, e.g. a budget or notice check that asks the user instead of refusing | `session/hooks/`; breadcrumbs would need a new kind | It runs before every model call (TTFT budget), so it must stay a pure check | Watch |
| #5476 request-wide `limits=` on Graph/Swarm | One budget across a composed run | multi-agent-patterns §4.2 | None until we run `strands.multiagent` | Spec sync (research 2b) |
| #6417 vended `programmatic_tool_caller` | Model-written code that calls tools in a loop, sharing the caller's limits and usage | `run_code` neighbourhood (`skill-code-sandbox.md`) | An extra (`pydantic-monty`). Inner approvals are refused | Watch |
| #4960 pluggable backoff with jitter | Full-jitter retries, so concurrent turns hitting one throttle don't retry in lockstep | `retry_strategy.py` | `model_retry`'s `delaySeconds` would vary per call | Watch |
| #6847 `ContextManager` strategy API | One configured context policy (overflow protection, large tool offloading) in place of `SlidingWindowConversationManager` and our `BoundedToolResultOffloader` subclass | `agent_factory.py:485`, `core/tool_result_offload.py` | Unknown: it must keep our preview bytes and the restore byte-identical (prompt-cache contract) | Scoping before v2.0.0 |

## model_info.json (curated ids)
No curated id in `curated-models.ts` changes (helper run on both wheels: all "unchanged"). New entries upstream: `gpt-6.3-astra` (`systemPromptPlacement: "message"`, `defaultEffort: "low"`, 1.05M context; our prod row is a catalog entry, not in `curated-models.ts`), and `zai.glm-5.4` (#6763; uncurated, and its 30m cache write is still unprobed, standing watch 2a).

## The bump PR must carry
- [ ] Bump both pins (`strands-agents==1.70.0`, `strands-agents[bidi]==1.70.0`) and `uv.lock`
- [ ] **Gate 1:** rewrite `test_retry_strategy.py:137` and `:245` against `strands.retry` (`_backoff.next_delay`), and assert the 4/8/16/32/64 s schedule
- [ ] **Gate 2:** decide #6959. Either a test showing a media-limit error trimming history is acceptable, with the user-visible result, or a mapping that keeps it a `stream_error`
- [ ] **Subtract:** delete `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` and `move_system_prompt_to_developer_message` once the shim tests show upstream's request is identical; update standing watch 2a's row
- [ ] `format_request` / `ModelProxy` A/B benchmark (`_model_proxy.py` changed, 43 diff lines), on an idle machine
- [ ] Full suite `uv run python -m pytest tests/ -n 3`
- [ ] Golden-request test on the new pin (passes here, see above)
- [ ] Smoke matrix interrupt/resume rows on dev after deploy (`ask_user_question_resume,tool_approval_resume,client_tool_call_resume,restore_after_reload,second_turn_cache`)
- [ ] Spec text: multi-agent-patterns §3 / §4.2 / §10 pin lines (research 2b Spec sync), and the shim comment in `bedrock_responses.py:303–311`

## Not checked
- **The A/B benchmark and the full suite.** This run had no bump-branch venv, and installing needs the developer's go-ahead. The 266 targeted tests ran on the 1.69.0-synced venv of another worktree, with each wheel put ahead of site-packages. They're owed by the bump PR.
- **#6438** against `is_transient_bedrock_fault`, to see whether part of our predicate can go.
- **#6962** beyond a grep of literal keys. Constants built elsewhere weren't traced.
- **Strands docs MCP:** not used this run.
- **Live probes:** none. GPT-6.3 Astra's developer-message caching was measured 12-13 with our shim, so upstream's placement only needs a byte comparison, not a new probe.
