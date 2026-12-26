# Strands 1.70.0 → 1.71.0 readout
> Reviewed 2026-12-25 with the `strands-release-review` skill, during the scheduled `kaizen-research` run (unattended). Pin: 1.70.0 (`backend/pyproject.toml:77`, #2903). Releases in range: python/v1.71.0 (2026-12-23).
> **Updated 2026-12-26** with a second pass that ran our code and tests on both wheels (a synced environment existed by then). It confirmed the gate against a live MCP server, found three tests that need changing, and corrected rows 3, 4 and 12.
> Wheels: sha256 verified from PyPI. Python files changed: 58 (1 new: `decisions/http_decision_model.py`). Requires-Dist: unchanged, so `tests/supply_chain/test_strands_agentcore_pairing.py` is unaffected.

## Verdict
**Bump to 1.71.0 with one real gate: stop Strands from swapping MCP tools into a live agent (#7146).** From 1.71.0, any `MCPClient` passed to an `Agent` follows the server's `tools/list_changed` notifications by default, and the new list goes into the registry before the *next model call of the same turn*. That rewrites `toolConfig`, and with it the whole cached prefix, and it skips our name-clash and 64-character checks. I reproduced it on the real wheels, then again through our real client against a live local MCP server. The fix is small and local, and the same run shows it works. The rest is light: Opus 5.6 and Sonnet 5.6 get upstream model info, and closing a stream early now cleans up properly.

There is no hurry. Nothing in 1.71.0 fixes a problem we have in production, so the gate should land with the bump. Three tests also need a small change; no production code does, apart from the gate.

## Prompt-cache impact
- **Bedrock Claude (measured 2026-12-26):** no request bytes change at deploy. The golden-request test passes on both wheels, Opus 5.6 and Sonnet 5.6 included. In `bedrock.py`, the format path changes only for `json`/`xml` documents (now sent as `txt`) and for `strict_tools` schemas.
- **Any family, after deploy: a new way to lose the prefix.** #7146 (Gate 1) rewrites `toolConfig` mid-conversation whenever a connected MCP server announces a tool change.
- **Strict side calls (`document_extract`, `record_checklist`) (reasoned):** #7010 moves numeric, length and array bounds into descriptions. Our generated schemas emit no such bounds (`apis/shared/extraction/schema.py:14–18`), so the bytes should not change. The extraction tests should confirm it.
- **OpenAI Responses, Mantle, Gemini, Nova (reasoned):** no request change found on a path we run.
- **Deploy cost:** no deliberate prefix rewrite expected.

## Changes
| # | Upstream | Verdict | Where it lands for us | Why |
|---|---|---|---|---|
| 1 | #7146 swap an agent's MCP tools when the server's list changes | **Gate** | `agents/main_agent/integrations/mcp_apps.py:891` (`UICapableMCPClient`), `integrations/gateway_mcp_client.py:95` (`FilteredMCPClient`), `tools/tool_name_conflicts.py:67,204` | See Gate 1 below |
| 2 | #7447 model info for Claude Opus 5.6 and Sonnet 5.6 | Adopt | `lookup_model` for both ids; `apis/shared/extraction/extractor.py:159–166` | 1.70.0 has no entry for either (helper: `None -> claude-opus-5-6`). Upstream now knows both refuse a forced tool choice. We already pass that ourselves, so extraction does not change. `max_tokens` stays ours |
| 3 | #5347 close nested stream generators on early `aclose()` | Inert until we close the stream | `streaming/stream_coordinator.py:768,774` | Upstream closes the whole chain when a caller closes `stream_async()`. We never close it: with 1.71.0, closing `_merge_agent_status`, or `process_agent_stream` under it, leaves the model stream open, and only `agent_stream.aclose()` closes it. In practice the stream still ends within 0.3 s on both wheels, once the references are dropped. Our interrupted-turn tests pass unchanged. See Unlocks |
| 4 | #7363 empty `tool_use` replies go through the retry strategy | Accept | `core/retry_strategy.py` (`TransientModelRetryStrategy.is_retryable`) | Measured with a model that always sends an empty tool reply: **4 model calls instead of 3**, all metered. Any text in those replies reaches the user once per attempt (`try1 try2 try3 try4`), as it already does on 1.70.0. No `model_retry` event, because the wait is zero. The failure still ends as the same `agent_error`. New: our strategy can now see this retry and refuse it, where the old counter was out of reach |
| 5 | #7309 unknown content blocks are kept in history and left out of requests | Adopt | every restored history | Helps a rollback after a newer SDK has written a block. Adds one scan of the messages per model call: about 20 µs (measured) |
| 6 | #7163 Gemini and Anthropic streams stop on cancel | Adopt | Gemini rows; Stop | A stopped Gemini turn closes its HTTP response |
| 7 | #7218, #7219, #7245 Nova Sonic provider rewrite and voice history fixes | Adopt, test first | `agents/main_agent/voice_agent.py:337` | We pass only public arguments (`model_id`, `voice`, `audio`, `region`), and our sample rates are in the allowed set. The provider's internals were rewritten, so run one real voice session on dev |
| 8 | #7010 strict tool bounds moved to descriptions | Inert | `extraction/schema.py:14–18`; `builtin_tools/watch_report_tool.py:101` | Only `strict_tools=True` calls are affected, and those schemas carry no bounds. Turn-path tools with bounds are not strict |
| 9 | #7206 JSON and XML documents accepted, sent as `txt` | Inert | attachments | We don't build `json`/`xml` document blocks today |
| 10 | #7254 summarizer prompt keeps tool results | Inert | — | Compaction is ours |
| 11 | #7198, #7287 Graph/Swarm fixes and `max_concurrency` | Inert | no `strands.multiagent` import in `backend/src` | See Unlocks |
| 12 | #7313, #7229 decision models; #7285 steering handlers; #7236, #7288 storage hardening | Inert | not used | Our `session/hooks/steering.py` is not Strands' steering plugin. For #7313, see Unlocks |
| 13 | `ToolRegistry.registry` is now a property over `_registry`, replaced on a refresh (#7146) | Inert | `agents/main_agent/tool_set.py:95`; `context_itemization.py` | We only read it. `get_all_tool_specs()`, the method the tool-search design overrides, is unchanged |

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

**How reachable it is: run against a live server (2026-12-26).** A local MCP server adds a 70-character tool and `b_tool` during a turn and announces it. The client is our `UICapableMCPClient`, over our transport, after our pre-flight and `resolve_tool_name_conflicts`:

| Wheel | Connection | Tool list changed mid-turn? |
|---|---|---|
| 1.70.0 | older protocol, with a session | No |
| 1.71.0 | older protocol, with a session | **Yes**: `b_tool` and the 70-character name were both sent |
| 1.71.0 | older protocol, stateless server | No: there is no stream to push on |
| 1.71.0 | MCP 2026-07-28, started by our pre-flight | No: it started before the listener was added, so no subscription opened |
| 1.71.0 | MCP 2026-07-28, started by the `Agent` | **Yes** |
| 1.71.0 | older protocol, client wrapped in `NameExcludingToolProvider` | No: **the fix works** |

So the exposed servers are third-party ones on an older protocol that keep a session. The change also lands between turns, on a cached agent. How many catalogued servers announce changes is still unknown.

**Fix.** Keep `MCPClient` from being recognised as a refreshable provider: either always wrap clients in `NameExcludingToolProvider` (public API; `isinstance(provider, MCPClient)` is then false), or override `_add_tools_changed_listener` as a no-op on both client classes (smaller, but a private name). Prefer the wrapper, and check `context_itemization.py:230`, which reads the client's class name.

**Test:** build an agent with a client, fire `_refresh_loaded_tools()` with a longer list, and assert `get_all_tool_specs()` is unchanged.

## Unlocks
| Upstream | Unlocks | Lands on | Costs speed / quality / cost | Next step |
|---|---|---|---|---|
| #7313 `HttpDecisionModel`, `AWSSigV4Auth` | A client for a self-hosted Decider behind a Lambda URL or API Gateway, signed with IAM. This meets criterion 5 of `docs/specs/decision-primitive.md` §5.5 ("A client exists"), which says Strands ships none | decision-primitive §5.5 | None until used. Criterion 3 (hosting cost against volume) still blocks it | Spec sync, with the bump |
| #5347 early close | Stop the model and tools at once when we abandon a turn, with trace spans ended properly | `stream_coordinator.py:768`: close `agent_stream` when the merge ends | None before the first token | Small follow-up after the bump |
| #7146 `on_tools_changed` semantics | Pick up a server's new tools without a new conversation, applied at a point we choose (a new session, or after compaction, when the prefix is re-written anyway) | `external_mcp_client.py` | A full prefix re-write each time it applies | Watch |
| #7287 `GraphBuilder.set_max_concurrency` | A cap on parallel nodes, as workflow runs already have | multi-agent-patterns §4.2 | None until we run `strands.multiagent` | Spec sync, with the bump |
| #6404 deferred tools searched through the provider's tool search | Large tool sets without sending every spec | `docs/specs` tool-search design (#2925) | TypeScript only today; the Python wheel gets just the `deferredToolLoading` data, unread | Watch; compare with the #2925 design |

## model_info.json (curated ids)
- `us.anthropic.claude-opus-5-6`, `us.anthropic.claude-sonnet-5-6`: **new entries.** Read by the Python SDK: `forcedToolChoice: false`, `nativeStructuredOutput: true`, `promptCaching: cachePoints`, `serverSideSummary: true` (turned off by `BedrockModel`), `temporaryMessages: true`, `acceptedMimeTypes`, 1M context and 128K output.
- GPT-5.4 to GPT-6: `deferredToolLoading: native`, not read by the Python SDK.
- Every other curated id: unchanged.

## The bump PR must carry
- [x] Both pins (`strands-agents`, `strands-agents[bidi]`), `uv.lock`, and the scheduled-runs Lambda requirements
- [x] **Gate 1** with its test: `pin_mcp_tool_lists` (`tools/tool_name_conflicts.py`), called last in `BaseAgent._build_filtered_tools`, which builds the tool list for chat and voice alike
- [x] `tests/agents/main_agent/core/test_retry_end_to_end.py:110,131`: use a tiny non-zero backoff. The tests set it to 0, and 1.71.0 emits no throttle event for a zero wait. Production waits 2, 4 and 8 s, so users still see the retry notice
- [x] `tests/agents/main_agent/test_voice_agent.py:175`: it looks for a source line that upstream refactored. The provider still reads `usage["details"]["delta"]`, so billing by delta holds
- [ ] Smoke interrupt/resume rows on dev, plus one voice session (row 7)
- [x] Spec text: decision-primitive §5.5 criterion 5
- [ ] Spec text: the multi-agent-patterns pin lines (`:61`, `:137`, `:347`) go in their own spec-sync PR, at **1.71.0**

## Test runs (2026-12-26, both wheels, our code at `5002585d9`)
- **With the bump applied (guard and test fixes): full suite on 1.71.0, 24,648 pass, 0 fail, 5 skipped.** The live-server check through `pin_mcp_tool_lists` keeps the tool list fixed on both exposed connection types. The lines below are from before the change.
- Full suite on 1.71.0: 24,641 pass, 3 fail, 5 skipped. The three are the ones listed above, and all three pass on 1.70.0. The full suite was not repeated on 1.70.0.
- Golden requests, cache points, tool order, retry, interrupted turns, name conflicts, extraction and voice contracts: 1,779 pass on 1.70.0; 1,776 pass and the 3 above fail on 1.71.0.
- Request building, 40 tools, 60k-character system prompt, 41 messages, Sonnet 5.6 (median): `format_request` 65 → 78 µs, `ModelProxy._prepare` 35 → 55 µs. About 0.03 ms more per model call, with identical request bytes. Two runs per wheel agree within 2 µs. The machine was not fully idle (load about 5).

## Not checked
- **Which catalogued MCP servers announce tool changes.** Needs a signed-in connection to each.
- **Nothing was deployed.** The dev smoke rows and a real voice session are still owed.
- **Language of each dropped lead:** taken from its label, not from each PR's file list. The wheel diff covers every Python file that changed.
