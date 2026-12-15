# Strands 1.67.0 → 1.69.0 readout

> Reviewed 2026-12-04 with the `strands-release-review` skill, inside the weekly `kaizen-research` run. Pin: **1.65.0** (the 1.67.0 bump queued on 2026-11-27 hasn't opened). This readout covers the delta python/v1.68.0 (2026-11-27) and python/v1.69.0 (2026-12-03); 1.65.0 → 1.67.0 is covered by [`strands-1-67-0-readout.md`](strands-1-67-0-readout.md), and its gates and checks carry forward unchanged.
> Wheels: sha256 verified from PyPI. Python files changed: 26 (1 new package, `vended_interventions/dogwood`). Requires-Dist: adds `dogwood-aws` under the `all` and `dogwood` extras only; `mcp` and `anthropic` ranges unchanged.

## Verdict

**Bump straight to 1.69.0 rather than 1.67.0, but carry two new gates.** (1) 1.68.0 turns on encrypted reasoning replay for every *stateless* OpenAI Responses call (#6604): our GPT rows never set `stateful`, so every GPT call gains `include: ["reasoning.encrypted_content"]` and replays reasoning items in history. That is a request-shape change on bedrock-runtime Responses and Mantle that nobody has probed, and a prefix rewrite plus a per-turn input increase for every GPT session. (2) 1.68.0's `acceptedMimeTypes` makes `ModelProxy` replace media a model doesn't accept with an "omitted" note **before** our per-call projections run, and Ergo 1.0 (curated 12-02) is listed with an empty list, so a `.docx` our documents-as-text projection would have rendered for Ergo becomes "[document omitted]". Claude request bytes don't change, by reading of the diff; the golden test is owed by the bump PR. There are two Adopt rows (Stop during a retry backoff; Stop before a model call) and one Subtract candidate.

## Prompt-cache impact

- **Bedrock Claude:** reasoned unchanged. #6608 tags Claude reasoning with `providerData` in the *stored* message, but `_format_request_message_content` whitelists `text`/`signature`/`redactedContent`, so it never reaches Converse. #6538 moves the last-user-message cache point past trailing non-PDF documents instead of before the first one; with `CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` on (dev and prod) those blocks are already text when placement runs, and the point sits on the last user message only, so no stored prefix moves. Owed: `test_bedrock_golden_requests.py` on the new pin.
- **OpenAI Responses (bedrock-runtime and Mantle):** **changes.** Every stateless request adds `include: ["reasoning.encrypted_content"]`, and history replays reasoning items for the configured model (#6604); tool outputs now precede user text in one message (#6610), which moves bytes in any GPT turn that carried a mid-turn steer. Every live GPT session re-writes its prefix once, and each turn after carries the replayed reasoning as input. Unmeasured.
- **Bedrock GPT on Converse (#6548/#6607):** inert. Every curated GPT row is `apiMode: 'responses'` (`curated-models.ts:647`, `bedrockResponsesDefaults()` at `:1119`). A deployment that hand-adds a GPT-5.6 Converse row would get Strands' cache points, which watch 2a says to measure before trusting.
- **Nova, Gemini, Ergo:** Ergo gains a `model_info` entry (`promptCaching: auto`, `forcedToolChoice: true`, 1M context). Nothing else.

## Changes

| # | Upstream | Verdict | Where it lands for us | Why |
|---|---|---|---|---|
| 1 | #6604 keep Responses reasoning across stateless turns | **Gate** | `apis/shared/models/bedrock_responses.py`, `apis/shared/models/mantle.py` (no `stateful` passed, so `store=False` at `openai_responses.py:712`) | New `include` field and replayed reasoning on every GPT call. Probe one GPT-6 and one GPT-5.6 turn with tools on dev (does bedrock-runtime accept `include`? the fallback at `openai_responses.py:1163` only catches a refused *replay*, not a refused `include`), and price the replay against the release ledger before deploy. If it costs more for no quality gain, pass a `model_info` override that clears `reasoning_provider` |
| 2 | #6585 `acceptedMimeTypes` + `ModelProxy` omits unaccepted media | **Gate** | `apis/shared/models/history_projection.py:22` wraps `model.stream`, which `ModelProxy._prepare` calls *after* its own replacement; Ergo row in `curated-models.ts` | For Ergo (`acceptedMimeTypes: []`) a docx/csv/md block is replaced before `document_cap`'s text projection can render it. Fix: a `model_info` override for Ergo (`accepted_mime_types=None`) in `model_config.py`, or project before the proxy. Test: an Ergo turn with a `.docx` reaches the model as text |
| 3 | #6577 interrupt retry backoff on cancellation | **Adopt** | `stream_coordinator.py:252` (per-turn `cancel_signal`) | Stop during a throttle backoff now ends at once instead of after the sleep (`event_loop/_retry.py`) |
| 4 | `ModelProxy.stream` returns `cancelled` before a model call when the signal is set | **Adopt** | `chat_agent.py:441` | A Stop between tool rounds no longer pays one more model call |
| 5 | #6608 tag Claude / Gemini signed reasoning with its vendor | **Guard** | stored messages (`TurnBasedSessionManager` restore); `sessions/models.py` uses pydantic's default `extra="ignore"` | A cross-vendor switch now sends Claude reasoning to GPT as text only, which is better than today. Guard: a restore round-trip keeps `providerData`, or the next switch silently treats old blocks as untagged (harmless, but untested) |
| 6 | #6538 cache point steps back over trailing non-PDF documents | **Inert** (prod config) | `bedrock.py` auto placement | Documents-as-text is on everywhere we run; would matter only with it off |
| 7 | #6548/#6607 GPT-5.6+ cache points on Converse | **Inert** | none (all GPT rows are Responses) | see Prompt-cache impact |
| 8 | #6610 Responses tool outputs before user text | **Inert → covered by #1's probe** | mid-turn steering on a GPT turn | Byte change only on a steered GPT turn |
| 9 | #6652 `searchResult` blocks and citations on Bedrock | **Inert** (unlock below) | — | We send no `searchResult` blocks today |
| 10 | #6611 keep the current request through mid-loop summarization | **Inert** | — | We don't use Strands' context manager (our compaction is our own) |
| 11 | #6675 `amazon.ergo-1.0` model info | **Adopt** | Ergo row | Strands now knows Ergo's limits and `forcedToolChoice`, which `document_extract` reads only if `DOCUMENT_EXTRACT_MODEL_ID` names Ergo |
| 12 | #4208 `Model.stream()` declares `model_state` / `dynamic_trailing_blocks` | **Inert** | `history_projection.py` passes `*args, **kwargs` through | Signature only |
| 13 | #6586 Dogwood authorization handler, #5619 SageMaker, #5998 Gemini 429 | **Inert** | — | Providers/extras we don't run |

Dropped as TypeScript, CLI, site or harness-only: #6528 (`manage_background_task`, harness), #6027/#6579/#6581/#6572/#6573/#6650 (CLI), #6447 (Rust SDK).

## Unlocks

| Upstream | Unlocks | Lands on | Costs speed / quality / cost | Next step |
|---|---|---|---|---|
| #6652 `searchResult` blocks with citations | Web Search and KB retrievals returned as `searchResult` blocks, so Claude cites them natively instead of us asking for citations in prose; pairs with `verify_sources`' provenance states | `<target>___WebSearch` result shaping, `document_read`'s KB query | unknown quality gain; a tool-result shape change, no `toolConfig` change | scoping note, after the bump |
| #6585 `acceptedMimeTypes` | a library-native version of our `text_only_input` projection | `apis/shared/models/text_only_input.py` | none, if notes match | **Subtract** candidate: retire `text_only_input` once the catalog's text-only rows all have model info |
| #6604 encrypted reasoning replay | GPT keeps its chain of thought across tool rounds without `store=True` | GPT rows | input tokens per turn; quality unmeasured | measure in Gate #1 |

## model_info.json (curated ids)

Every Claude and GPT curated id gains `acceptedMimeTypes` (Claude: the 13 Converse types; GPT: `image/*`-subset, `application/*`, `text/*`), read by `ModelProxy._without_unaccepted_media` only when a call carries media. `us.amazon.ergo-1.0` gains an entry: `acceptedMimeTypes: []`, `promptCaching: auto`, `forcedToolChoice: true`, `nativeStructuredOutput: true`, `contextWindow: 1048568`, `maxOutputTokens: 131072`, `defaultEffort: medium` (not read by the Python SDK). Kimi K3/K3.1, Qwen Coder and Nova 2 Sonic: no entry.

## The bump PR must carry

- [ ] Everything in `strands-1-67-0-readout.md`'s list (#6218 metered-retry proof, `sort_tools` guard, golden test, A/B benchmark, full suite, smoke interrupt/resume rows).
- [ ] Gate 1: a dev probe of one GPT-6 and one GPT-5.6 tool turn on the new pin (request accepted with `include`; reasoning replayed; cost per turn vs. 1.65.0 from the `C#` rows), and the decision to keep or switch off replay.
- [ ] Gate 2: the Ergo `accepted_mime_types` override (or the projection order fix) and its `.docx` test.
- [ ] Guard: restore keeps `providerData` on a Claude reasoning block.
- [ ] CLAUDE.md: none of its lines are made stale by this delta.

## Gate 1 dev probe (2026-12-12): passed

The bump shipped in #2749 (merged to `develop` 2026-12-12) and reached dev at 19:59 UTC the same day. The probe ran on dev as the eval user, with no real user's data involved:

- **The request is accepted.** On GPT-6 Sol, GPT-5.6 Sol and Kimi K3.1, `smoke_turns.py --only plain_first_turn,second_turn_cache,restore_after_reload,tool_turn` passed 12 of 12 rows. On each GPT model, a three-turn session also ran with no errors: a reasoning tool turn, a two-tool turn, then a plain turn.
- **Reasoning is replayed.** The stored assistant messages in AgentCore Memory carry `reasoningContent` blocks with `providerData` (encrypted on both GPT models, `reasoningText` on Kimi). GPT-6 Sol produces no reasoning on a one-word prompt, so a probe of replay needs a prompt that makes the model think.
- **The prefix holds.** Every call after a session's first was `cacheStatus: hit`, including the calls on later turns that restored encrypted reasoning from history. `cacheReadInputTokens` grew call by call, with cache writes of 24–199 tokens. Each tool round's write is about the previous call's output plus the tool result, so the reasoning is appended once and read from the cache after that.
- **Cost.** Replay adds each round's reasoning tokens to history: one cache write at 1.25× the input rate, then a 0.1× read on each later call. This is reasoned from the rows: the eval user has no 1.65.0 rows on these models to compare. Read the GPT rows in the 1.43.0 release readout. The probe spent about $0.17.
- **How it was read.** The eval user gets a 403 from `GET /admin/costs/sessions/{id}/calls`. The `C#` rows were therefore read from the sessions-metadata table (`SessionLookupIndex`, `GSI_PK = SESSION#<id>`), and the stored blocks from `bedrock-agentcore list_events`.

No replay override is needed. Gate 1 no longer holds the prod release.

## Follow-through (2026-12-13)

These five unlocks from this readout and the 1.67.0 readout were checked against the installed 1.69.0 wheel and prod.

| Upstream | Outcome | Evidence |
|---|---|---|
| #5933 `sort_tools` | **Adopted.** `AgentFactory.create_agent` passes `sort_tools=True` | `create_agent` is our only `Agent(...)` build. Each registry reader (`prefix_fingerprint`, `context_attribution`, the handoff brief, `stream_coordinator`'s count) calls `get_all_tool_specs()`, which sorts when the flag is set, so all of them see the order sent to the model. `test_tool_config_order.py` now pins name order through the factory. There is no new code to delete: our old order was registration order, not an ordering step. The gain is that a server's `tools/list` order and our builder order can no longer reach the prefix. An upstream default flip is now a no-op for us. **Cost:** one `toolConfig` re-write for each conversation still inside its cache TTL at deploy (5 minutes, or 1 hour at the long TTL). Idle sessions re-write at that point anyway. Spec size is unchanged, so `measure_tool_spec_tokens.py` reports no growth |
| #6652 native citations | **Scoped**, not built | [`native-citations.md`](native-citations.md) |
| #5699 dynamic tool loading | **Not available in Python** | TypeScript-only: every changed file is under `strands-ts/`, and the 1.69.0 wheel has no deferral of `toolSpecs`. The queue item is marked blocked |
| #5297 MCP `auto_reconnect` | **Left off** | Prod Runtime logs, 2026-11-13 to 12-13: 18 `tool execution failed` lines from `strands.tools.mcp.mcp_client`, 9 of them with an exception record. Six are `_MCPCallCancelledError` (user Stop), one is `MCPError -32603` (server internal error), and two are `MCPError -32000` in one trace on 11-19. Only those two match a dropped connection, so at most one turn in 30 days would have been retried. That doesn't justify the risk of running a non-idempotent call twice. Revisit if the efficiency review shows transport failures |
| #6585 `acceptedMimeTypes` replacing `text_only_input` | **Declined** | `ModelProxy` drops unaccepted media *before* `model.stream`, and our projections wrap `model.stream`. If a text-only model reported `()`, a `.docx` that documents-as-text would render becomes "[document omitted]": Gate 2's Ergo bug again, on every text-only row. The bump already tells Strands to accept every type (`_leave_media_to_our_projections`), so our catalog row still decides what a model reads. This becomes possible only if Strands lets a projection run before its media filter |

## Not checked

- The golden-request test and the `ModelProxy` A/B benchmark: this run doesn't install into a venv. `ModelProxy._prepare` gained two passes (`_without_foreign_reasoning`, `_without_unaccepted_media`); both return early without reading `model_info` when no tagged reasoning or media is present, so the common turn adds two list scans. Benchmark owed. (Both were done in #2749: the golden suite passed, and the TTFT cost of +48 µs per call was accepted on 12-08.)
- Strands docs MCP: the `strands-docs` server timed out on connect this run.
- ~~Whether bedrock-runtime's Responses endpoint accepts `include: ["reasoning.encrypted_content"]`: Gate 1.~~ It does: see the Gate 1 dev probe above.
