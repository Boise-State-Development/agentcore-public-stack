# Strands 1.70.0 → 1.71.0 readout
> Reviewed 2026-12-25 with the `strands-release-review` skill, during the scheduled `kaizen-research` run (unattended). Pin: 1.70.0 (`backend/pyproject.toml:77`, #2903). Releases in range: python/v1.71.0 (2026-12-23).
> Wheels: sha256 verified from PyPI. Python files changed: 58 (1 new: `decisions/http_decision_model.py`). Requires-Dist: unchanged, so `tests/supply_chain/test_strands_agentcore_pairing.py` is unaffected.

## Verdict
**Bump to 1.71.0 with one real gate: stop Strands from swapping MCP tools into a live agent (#7146).** From 1.71.0, any `MCPClient` passed to an `Agent` follows the server's `tools/list_changed` notifications by default, and the new list goes into the registry before the *next model call of the same turn*. That rewrites `toolConfig`, and with it the whole cached prefix, and it skips our name-clash and 64-character checks. I reproduced it on the real wheels. The fix is small and local. The rest is light: Opus 5.6 and Sonnet 5.6 get upstream model info, and closing a stream early now cleans up properly.

There is no hurry. Nothing in 1.71.0 fixes a problem we have in production, so the gate and the owed test runs should land first.

## Prompt-cache impact
- **Bedrock Claude (reasoned, not measured):** no request bytes change at deploy. In `bedrock.py`, the format path changes only for `json`/`xml` documents (now sent as `txt`) and for `strict_tools` schemas. **The golden-request test did not run**: no synced environment was available (see Not checked).
- **Any family, after deploy: a new way to lose the prefix.** #7146 (Gate 1) rewrites `toolConfig` mid-conversation whenever a connected MCP server announces a tool change.
- **Strict side calls (`document_extract`, `record_checklist`) (reasoned):** #7010 moves numeric, length and array bounds into descriptions. Our generated schemas emit no such bounds (`apis/shared/extraction/schema.py:14–18`), so the bytes should not change. The extraction tests should confirm it.
- **OpenAI Responses, Mantle, Gemini, Nova (reasoned):** no request change found on a path we run.
- **Deploy cost:** no deliberate prefix rewrite expected.

## Changes
| # | Upstream | Verdict | Where it lands for us | Why |
|---|---|---|---|---|
| 1 | #7146 swap an agent's MCP tools when the server's list changes | **Gate** | `agents/main_agent/integrations/mcp_apps.py:891` (`UICapableMCPClient`), `integrations/gateway_mcp_client.py:95` (`FilteredMCPClient`), `tools/tool_name_conflicts.py:67,204` | See Gate 1 below |
| 2 | #7447 model info for Claude Opus 5.6 and Sonnet 5.6 | Adopt | `lookup_model` for both ids; `apis/shared/extraction/extractor.py:159–166` | 1.70.0 has no entry for either (helper: `None -> claude-opus-5-6`). Upstream now knows both refuse a forced tool choice. We already pass that ourselves, so extraction does not change. `max_tokens` stays ours |
| 3 | #5347 close nested stream generators on early `aclose()` | Adopt, test first | `streaming/stream_coordinator.py:768` and its interrupted-turn handling (`:2060`) | An abandoned stream now closes the model and tool generators at once and ends its spans as cancelled. After-model and after-tool hooks no longer run while closing. Our interrupted-turn tests must pass on the new wheel |
| 4 | #7363 empty `tool_use` replies go through the retry strategy | Adopt | `core/retry_strategy.py` (`TransientModelRetryStrategy.is_retryable`) | `super().is_retryable` now covers `EmptyToolUseException`. It is retried without a wait inside our 4-attempt budget, where the loop used to allow 2 retries of its own. No `model_retry` event is emitted for a zero wait. `AfterModelCallEvent` hooks see an exception where they used to see a reply |
| 5 | #7309 unknown content blocks are kept in history and left out of requests | Adopt | every restored history | Helps a rollback after a newer SDK has written a block. Adds one scan of the messages per model call (benchmark owed) |
| 6 | #7163 Gemini and Anthropic streams stop on cancel | Adopt | Gemini rows; Stop | A stopped Gemini turn closes its HTTP response |
| 7 | #7218, #7219, #7245 Nova Sonic provider rewrite and voice history fixes | Adopt, test first | `agents/main_agent/voice_agent.py:337` | We pass only public arguments (`model_id`, `voice`, `audio`, `region`), and our sample rates are in the allowed set. The provider's internals were rewritten, so run one real voice session on dev |
| 8 | #7010 strict tool bounds moved to descriptions | Inert | `extraction/schema.py:14–18`; `builtin_tools/watch_report_tool.py:101` | Only `strict_tools=True` calls are affected, and those schemas carry no bounds. Turn-path tools with bounds are not strict |
| 9 | #7206 JSON and XML documents accepted, sent as `txt` | Inert | attachments | We don't build `json`/`xml` document blocks today |
| 10 | #7254 summarizer prompt keeps tool results | Inert | — | Compaction is ours |
| 11 | #7198, #7287 Graph/Swarm fixes and `max_concurrency` | Inert | no `strands.multiagent` import in `backend/src` | See Unlocks |
| 12 | #7313, #7229 decision models; #7285 steering handlers; #7236, #7288 storage hardening | Inert | not used | Our `session/hooks/steering.py` is not Strands' steering plugin |

Dropped as TypeScript-, Rust- or site-only from their labels: the `(TypeScript)`, `(Rust)`, `(ts)`, `site`, `docs`, `ci` and `test` lines. #6404 (search deferred tools) reads as shared but touches only `strands-ts/` and `shared/` (a README and `model-info.json`).

### Gate 1: #7146
**What changed.** `ToolRegistry` registers a listener on every `MCPClient` it is given. When the client refreshes, the new list is queued and applied by `_apply_provider_refreshes_before_model_call()`, or at the end of the invocation.

**Reproduced on both wheels** with a stub client that has our shape (an `MCPClient` subclass passed as a tool provider, `sort_tools` on). The server's list grows from one tool to three during a turn:

| Wheel | Tools at build | Tools at the next model call of the same turn |
|---|---|---|
| 1.70.0 | `a_tool` | `a_tool` |
| 1.71.0 | `a_tool` | `a_tool`, `b_tool`, and a 70-character name |

**What it breaks for us:**
- **Cost:** `toolConfig` sits ahead of the system prompt and history, so the change re-writes the whole prefix. CLAUDE.md forbids a tool spec differing between turns for this reason. On Claude 5.5 and 5.6 it also puts replayed thinking behind a changed prefix, which `drop_block` then drops.
- **Failed turns:** `resolve_tool_name_conflicts` runs once, at build. A refreshed name over Bedrock's 64-character limit reaches the request unchecked.
- **Paused turns:** a resume must send the `toolConfig` that paused.

**How reachable it is.** Our own per-tool filters still apply, because the refresh re-lists through our `list_tools_sync` overrides. External clients are started by the pre-flight and the gateway client by the conflict check, both before the registry adds its listener. So on MCP 2026-07-28 connections no subscription opens. Servers on **older protocol versions push the notification unprompted**, and those are the reachable case. This part is read from the code, not run against a live server. How many catalogued servers send it is unknown.

**Fix.** Keep `MCPClient` from being recognised as a refreshable provider: either always wrap clients in `NameExcludingToolProvider` (public API; `isinstance(provider, MCPClient)` is then false), or override `_add_tools_changed_listener` as a no-op on both client classes (smaller, but a private name). Prefer the wrapper, and check `context_itemization.py:230`, which reads the client's class name.

**Test:** build an agent with a client, fire `_refresh_loaded_tools()` with a longer list, and assert `get_all_tool_specs()` is unchanged.

## Unlocks
| Upstream | Unlocks | Lands on | Costs speed / quality / cost | Next step |
|---|---|---|---|---|
| #7146 `on_tools_changed` semantics | Pick up a server's new tools without a new conversation, applied at a point we choose (a new session, or after compaction, when the prefix is re-written anyway) | `external_mcp_client.py` | A full prefix re-write each time it applies | Watch |
| #7287 `GraphBuilder.set_max_concurrency` | A cap on parallel nodes, as workflow runs already have | multi-agent-patterns §4.2 | None until we run `strands.multiagent` | Spec sync, with the bump |
| #6404 deferred tools searched through the provider's tool search | Large tool sets without sending every spec | `docs/specs` tool-search design (#2925) | TypeScript only today; the Python wheel gets just the `deferredToolLoading` data, unread | Watch; compare with the #2925 design |

## model_info.json (curated ids)
- `us.anthropic.claude-opus-5-6`, `us.anthropic.claude-sonnet-5-6`: **new entries.** Read by the Python SDK: `forcedToolChoice: false`, `nativeStructuredOutput: true`, `promptCaching: cachePoints`, `serverSideSummary: true` (turned off by `BedrockModel`), `temporaryMessages: true`, `acceptedMimeTypes`, 1M context and 128K output.
- GPT-5.4 to GPT-6: `deferredToolLoading: native`, not read by the Python SDK.
- Every other curated id: unchanged.

## The bump PR must carry
- [ ] Both pins (`strands-agents`, `strands-agents[bidi]`), `uv.lock`, and the scheduled-runs Lambda requirements
- [ ] **Gate 1** with its test
- [ ] The golden-request, cache-point and tool-order tests on the new pin
- [ ] The interrupted-turn, force-stop and unfinished-turn metering tests (row 3), and the retry tests (row 4)
- [ ] `format_request` / `ModelProxy` A/B benchmark on an idle machine (`_model_proxy.py` changed)
- [ ] Full suite, `uv run python -m pytest tests/ -n 3`
- [ ] Smoke interrupt/resume rows on dev, plus one voice session (row 7)
- [ ] Spec text: multi-agent-patterns pin lines

## Not checked
- **No test of ours ran against either wheel.** The only environment on this machine is the main checkout's, which has `mcp` 1.30.0 against our 2.3.0 pin, so `conftest.py` fails to import on both wheels. Installing packages needs approval, so this run didn't. The golden tests, benchmark and full suite are all owed by the bump PR.
- **#7146 against a live MCP server.** The reproduction calls the refresh directly.
- **Language of each dropped lead:** taken from its label, not from each PR's file list. The 14 leads given a verdict were checked.
- **Strands docs MCP:** not used.
