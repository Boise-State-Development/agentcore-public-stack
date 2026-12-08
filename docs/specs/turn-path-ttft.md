# The turn path: request to first token

**Status:** assessment and plan, written 2026-09-29 against `develop` @ `e4646277`
(PR #1378 merged) with PR #1377 (`feature/agent-build-latency`) open.
**Progress (2026-10-03):** P2 shipped (#1395), P1a (#1396) and P1b (#1397, #1398) shipped
and read on dev, P4a shipped (#1400) and read on dev; P3a parked on the P1a readout. F5
(the per-turn history count) measured on a long conversation, then taken off the critical
path (#1403) and read on dev — see §5 P4. A KB agent's cold first turn spent 21.5s loading
two MCP servers in series; they now load concurrently (#1406, read on dev) — see §5 P3.
P3b (KB search ahead of the build) shipped (#1411) and read on dev. The agent-binding
"does this thread have messages?" check now costs one filtered `ListEvents` instead of a
full history read — see §5 P4. The managed KB search reads its record once (#1416, read on
dev): a managed follow-up's `rag_wait` is now the managed `Retrieve` itself — see §5 P3c.
**Progress (2026-11-26):** prewarm prepare built behind `SESSION_PREWARM_PREPARE_ENABLED` (off by default), not yet read on dev — see §5 P7.
**Supersedes nothing; it joins three specs that each cover one slice of this path:**
- `docs/specs/turn-latency-preamble.md` — the preamble (455ms → 22–37ms warm) and the
  decomposition of `agent_build`. Its PR-5 (split `agent_build.tools`) shipped as P1a below (#1396) and was read on dev 2026-10-01.
- `docs/specs/agent-state-feedback.md` — PR-3 deferred the agent build into the stream and
  narrates it (`preparing` / `prepared`).
- `docs/specs/agentcore-runtime-v2.md` — the Runtime V2 migration and the prewarm-on-intent
  idea (§5a).
**Assesses:** PR #1377, *perf: A/B the first-turn agent build (shared Memory clients,
off-loop build), default off.*

Labels: **Measured** = a number from dev or prod with a source. **Read** = read off the code
on this date. **Hypothesis** = inferred, not observed. The preamble spec records what
happens when those get confused (its "~53ms per GSI query" turned out to be boto3 client
construction on a throttled CPU), so the labels are load-bearing.

---

## 1. Why this document exists

A turn is the most complicated process in the app and nobody had one map of it. The handler
in `apis/inference_api/chat/routes.py` is ~2,200 lines in one function with two nested
generators closing over ~40 locals; the build it triggers spans `service.py`,
`base_agent.py`, `chat_agent.py`, `agent_factory.py`, `session_factory.py`,
`turn_based_session_manager.py`, `external_mcp_client.py` and two SDKs; the stream that
follows starts in `stream_coordinator.py` and hands off to Strands. Each spec above opened
one window on it. This document is the whole path, stage by stage, with what runs where,
what is network, what blocks the event loop, and which `turn_prelude` mark (if any) sees it.

Three things fall out of drawing it:

1. **The plan** (§5): where the time still is on a cold first turn, ordered so every change
   is measured before it is trusted, and leaning toward Runtime V2.
2. **The PR #1377 assessment** (§4): it aims at the right stage, half the fix lands lazily,
   and the arm that carries all the complexity buys something other than what it measures.
3. **A regression plan a cheaper model can execute** (§6): invariants that must never move,
   named tests per change, and the dev recipes that settle timing claims.

---

## 2. The map

### 2A. Before the handler (no server-side clock sees any of this)

| # | Stage | Where | What happens | IO | Cost (warm / cold) |
|---|---|---|---|---|---|
| A1 | Send | SPA | `fetch-event-source` `POST /api/chat/stream` with an `InvocationRequest` body (`session_id`, `message`, `model_id`, `enabled_tools`, `enabled_skills`, `file_upload_ids`, `rag_assistant_id`, …). The SPA mints the session id client-side. | — | — |
| A2 | Edge + BFF | CloudFront → ALB → app-api `chat_stream` (`apis/app_api/chat/proxy_routes.py`) | Cookie auth (`get_current_user_from_session`: BFF session row; user upsert throttled to 300s), CSRF. Reads `session_id` out of the body and sets the **runtime affinity header** `sha256(user_id, session_id)` so the turn lands on that user's conversation's own microVM (per user, so two users on one session id never share a container). Forwards `Authorization: Bearer <id token>` and `OAuth2CallbackUrl`. `httpx` `stream=True`; headers are relayed as soon as inference-api flushes them. | 1 DynamoDB read | **Measured** ~478ms warm for A2+A3 together (agent-state-feedback PR-3) |
| A3 | Data plane | AgentCore Runtime | Routes to the microVM pinned by the affinity header. **No microVM → cold start**: V1 pulls the image and boots the container (**Measured** cold turn 6.7s vs warm 3.75s end to end on 2026-09-19; AWS's V1 curve is 5.4s at 200MB); V2 restores a snapshot (**Asserted** ~2s flat). `/ping` is polled ~every 2s. Only `POST /invocations` and `GET /ping` are proxied. | — | 0 / 1.5–5s |
| A4 | Process start (cold only) | inference-api `main.py` lifespan | Starts `warmup.py` on a daemon thread: imports `strands_tools.calculator` (sympy), the agent factory modules, and builds one client each for `bedrock-runtime`, `bedrock-agentcore`, `dynamodb`, `s3` **on boto3's default session**. `/ping` answers immediately. | none (client construction only) | **Measured** container: `warmup step=boto:bedrock-runtime ms=6` after imports |
| A5 | Middleware | inference-api | Outermost `InvocationActivityMiddleware` (marks the container busy for the whole streamed body), CORS, `AgentCoreContextMiddleware` (workload token, callback URL, session id → contextvars), `StreamSafeGZipMiddleware` (forwards SSE headers immediately; stock GZip withheld them until the first token). Then `get_current_user_trusted` verifies the bearer. | — | ~ms |

**Two facts about A4 that matter later.** First, the warm-up parses service models into the
*default* boto3 session's loader. **Every fresh `boto3.Session()` re-parses** (**Measured**
on a laptop 2026-09-29: default-session second client 2ms; a client on a fresh session
150–170ms *every time*, for `bedrock-agentcore` and `bedrock-runtime` alike). The AgentCore
Memory SDK, `MemoryClient`, and Strands' `BedrockModel` all construct fresh sessions, so
today's warm-up does not reach them (§3 F2). Second, under V2 whatever the warm-up has
finished before the snapshot is taken is paid once per deploy, not once per session — and
whatever it has not is redone on every restore (`agentcore-runtime-v2.md` B2.2).

### 2B. Inside `POST /invocations`, before the stream opens

Every row here runs **before** the `StreamingResponse` returns, i.e. with no channel open
to the client. The `turn_prelude` log line and the `AgentCoreStack/TurnLatency` EMF record
carry one mark per stage; the mark column is the name to filter on.

Legend for IO: **D** DynamoDB, **S** S3, **M** AgentCore Memory, **B** Bedrock, **C**
tool catalog (DynamoDB through a per-process 60s `config_cache`, or a per-tool 10s
freshness cache), **R** RBAC (per-process TTL cache), **sync** = a synchronous boto3
call inside `async def`, which blocks the event loop for its round trip.

| # | Mark | What runs | IO | Warm (**Measured** post-#1198) |
|---|---|---|---|---|
| B1 | `preamble.ownership` | `load_session_meta`: **one** `SessionLookupIndex` query answering both "is this someone else's session" (→ 404) and "the caller's META row" (threaded as `session_meta` into everything below). | D ×1 sync | 6–7ms |
| B2 | `preamble.skills` | `_apply_enabled_skills_filter(await _resolve_accessible_skill_ids(...))` **only when** `enabled_skills` is non-empty (opt-in, D6). | R + skill catalog | ~0 (6–21 with skills) |
| B3 | *(unmarked)* | Model retirement resolve (`resolve_effective_model`, 60s catalog cache). Then the two **non-turn early exits**: `app_tool_call` and `app_context_update` (MCP Apps) build/reuse the agent with `cache_write=False` and return JSON. Then the **model access** RBAC check (row handed over from the retirement resolve, so no catalog read): a refusal streams a conversational denial here that persists nothing (`_forbidden_turn(..., persist=False)`), before B4–B5 write anything (no attachment-marker pop, no row pre-create, no title task) — unless quota is exceeded, which the refused path consults first so the quota message keeps precedence. Skipped for a non-resume retired-without-successor id, which B7 answers. | C, R | ~0 |
| B4 | `preamble.files` | `pop_pending_attachments` (snapshot; a write only if a marker exists) → `_select_recovered_attachments` → per-message file cap (`cap_message_attachments`; a folder counts one, after the files) → `resolve_files` (**one S3 GET per upload id**; the resolver asks `delivers_by_reference` first, so a reference row is never fetched), overlapped with the folder rows (`folder_attachment_ids`, flag-gated: **one GetItem per folder**, ≤2, in worker threads; none without folders) → dedupe → `plan_attachments` (`apis/shared/files/attachment_plan.py`: native / on_demand / tool / dropped per file, byte rules of the `legacy` profile, pure, ~70 µs for five files) → marker names. The model's rules (`refine_for_model`: text for a TEXT-only model or with documents-as-text) apply at B11, once the model is known. | S ×N, D ×0–2 | 1ms with no attachments |
| B5 | `preamble.session_state` | `ensure_session_metadata_exists` (a conditional `put_item` on a new session; snapshot short-circuit otherwise) → `clear_paused_turn`, `clear_pending_interrupts`, `clear_truncated_turn`, `clear_interrupted_turn` (all snapshot short-circuits; a write only when a marker exists) → `set_pending_attachments` (write if uploads) → **title task spawned** on a first turn (`generate_conversation_title`, Nova Micro in `to_thread`, persists in the background). | D 0–3 | 3–4ms |
| B6 | `preamble.quota` | `check_quota(session_total_cost=<from snapshot>)`: tier (cached), user cost summary (cached), session notice from the snapshot. Early return with a conversational message if exceeded. | cached | 5ms |
| B7 | *(unmarked)* | Retired-model denial (conversational). `_load_user_settings` (**one GetItem**, feeds default model + personal instructions). | R, D ×1 sync | ~6ms |
| B8 | `rag` | **Agent turns only** (`rag_assistant_id`, not resume). In order: `_session_has_messages` (mention turns only); `get_session_metadata` (**a second read of the META row**, outside the PR-2 snapshot); `get_assistant_with_access_check` (assistants table + shares); `resolve_invocation_agent` (version snapshot); `mark_share_as_interacted` (**write**, non-owner); `bump_last_used_at` (**conditional write every turn**, throttled to one real bump/day) + `resume_inactive_policies`; project gate (project row); `resolve_agent_invocation` (bound tools/skills/model/memory, RBAC); **knowledge-base search** (embedding + vector query; the one wait here the answer genuinely needs); prompt composition; memory hydration (`to_thread`); `get_session_metadata` (**third read**) + `store_session_metadata` (**full-row write every bound turn**). Every DynamoDB call in `assistants/service.py` constructs its own `boto3.resource("dynamodb")` (14 sites) rather than using `apis.shared.aws_clients` — the ~47ms-per-construction cost the preamble spec removed from `metadata.py` is still paid here. | D ×4–6 sync, KB | 0 on plain chat; unmeasured on agent turns |
| B9 | *(unmarked)* | Active custom prompt (`resolve_active_prompt_text`: a prompts-table read when the turn or session selects one); personal instructions composed for plain turns. | D 0–1 | ~0 |
| B10 | *(in `tools`)* | **Single-flight lease** `acquire_session_lease` (one conditional update; 409 if held) and, on a resume, `seed_steer_queue`. | D ×1 sync | ~6ms |
| B11 | `tools` | Non-resume: model fallback (`_resolve_fallback_model`: settings → catalog default → RBAC re-check), `_resolve_model_settings` (catalog cache; admin bounds/locks; the row's `inputModalities`), `_adapt_attachments_for_model` (returns at once unless the row is TEXT-only and the turn inlined a file; then documents become text off the loop — 0.5ms for 1 page, 22ms for 100, warm — and images are dropped with a note), attachment auto-enable (`_session_has_tabular` and `_session_has_presentation`, run concurrently: each a DynamoDB query unless memoized; RBAC per spreadsheet tool id; the deck gate checks its one id and RBAC first and skips its query when the id is already on or not granted), always-on union (catalog snapshot), **injected tool builders** (spreadsheet / artifact / word / workspace / excel / powerpoint / account / skill authoring / memory — closures, no IO; `@tool` decoration is a few ms per family, and skill authoring memoizes its seven per session: ~9ms on a session's first turn, ~0 after), `_build_document_tools` (`_session_has_documents`: a query unless memoized), cache-key material. Resume: `get_paused_turn` + an eager `get_agent` from the snapshot. | C, R, D 0–2 | 98–102ms warm, 196–244 cold — **never decomposed** |
| B12 | `stream_setup` | Citations list, the two generators wired, `StreamingResponse` returned. Headers flush here. | — | ~1ms |

**`agent_build` is not in this table** because on every non-resume turn it runs
*inside* the stream (C1 below). A resume builds eagerly, before the response opens, because
its interrupt ids are validated against the rebuilt agent before any byte is sent.

### 2C. Inside the stream, before the first token

| # | Mark / clock | What runs | IO | Cost |
|---|---|---|---|---|
| C1 | `agent_build.*` | `preparing` frame → `get_agent` → `prepared` frame (`durationMs`) → `turn_prelude` emitted → lease heartbeat task started. **The build is synchronous and runs on the event loop** (`create_agent` is called without `await`), so for its whole duration nothing else in the process runs: the title task cannot deliver, `/ping` cannot answer, and a server-side timer around it cannot fire (agent-state-feedback PR-3 learned this on dev). Sub-stages in §2D. | see 2D | **Measured** 1–49ms warm (cache hit); **~3300ms cold**. A hit on an agent whose build dropped an OAuth-gated server for missing consent adds one AgentCore Identity round trip per such provider, concurrently (~200ms on prod), and rebuilds once the user has connected |
| C2 | *(unmarked)* | `stream_with_quota_warning`: `quota_warning` / `quota_session_notice` / `agent_notice` / `citation` frames; attachment guidance; **`_build_tabular_inventory`** (when spreadsheet tools are enabled: KB file listing + session file listing — DynamoDB/S3 reads); MCP App context drain; recovery / interruption / slash-command notes; `agent.stream_async(...)`. | D/S 0–2 | ~0 unless spreadsheet tools |
| C3 | *(unmarked)* | `ChatAgent.stream_async` → `PromptBuilder.build_prompt` → **`StreamCoordinator.stream_response` head of turn**: env vars, fingerprint/cancel reset, lease stamped, `apply_pending_compaction` (**re-reads compaction state from DynamoDB every turn**, #751), `apply_document_offload`, `reset_stale_interrupt_state`, **`_get_initial_message_count` → `session_manager.list_messages` → `ListEvents` over the whole session history**, just for `len()` (§3 F5), display-text arm, MCP Apps broker subscribe. | D ×1, **M ×1 (full history)** | unmeasured; grows with history |
| C4 | coordinator `stream_start_time` | `agent.stream_async(prompt)` through `process_agent_stream` and the 100ms `_merge_agent_status` poll (which also polls the title). Strands `MessageAddedEvent` → SDK `append_message` (`CreateEvent`, `to_thread`) **and `retrieve_customer_context`**: up to two `RetrieveMemoryRecords` (preferences + facts namespaces) in a `ThreadPoolExecutor`, awaited before the model call, one attempt each with a bounded timeout (`memory_retrieval_timeout_seconds`). `BeforeInvocationEvent` / `BeforeModelCallEvent` hooks (status, attribution capture, fingerprint, ledger, census). `count_tokens` is local (`native_projection=False`). On a TEXT-only model only, `text_only_input` projects history before `count_tokens` and the request, replacing image/document/video blocks with text without touching the shared list: 0.04ms per call at 100 messages, 0.16ms at 400, 0.4ms at 1,000. Every other model is not wrapped. `ConverseStream` opens. | M ×1–3, B | unmeasured server-side except the model call |
| C5 | `first_token_time` | First `contentBlockDelta` with text. The persisted `time_to_first_token` field measures **C4 → C5 only** — it is a *model* TTFT and is blind to everything above it (preamble spec PR-1b). | — | — |
| C6 | — | app-api relays chunks (keepalive comments during silence); the SPA renders. | — | — |

### 2D. Inside the build (`get_agent` → `create_agent`, a cache miss)

| Sub-stage | What runs | IO | Cold (**Measured** 2026-09-19) |
|---|---|---|---|
| *(pre-mark)* | `get_freshness_hash(enabled_tools)`: per-tool `updated_at`, 10s TTL, **one `GetItem` per enabled tool on a cold cache**; skills freshness; cache key; hit → return. | C ×N | in `tools` (B11) |
| `prompt` | `ModelConfig.from_params`, `RetryConfig.from_env`, `SystemPromptBuilder`. | — | 160 |
| `registry` | `create_default_registry` (imports; sympy behind `calculator`), `ToolFilter`, `_register_external_mcp_tools`: a `ThreadPoolExecutor` + fresh event loop + `asyncio.run`, **one `get_tool` GetItem per enabled tool** (uncached; `repository.get_tool` is a direct `get_item`). | C ×N | 50 |
| `session_mgr` | `SessionFactory.create_session_manager`: `load_memory_config`; **`_discover_strategy_ids`** (`MemoryClient(region)` → 2 clients on a fresh session, then a control-plane `get_memory_strategies` call; `lru_cache` per process, so **once per fresh process = once per conversation**); retrieval config; `TurnBasedSessionManager(...)` → SDK ctor builds **`MemoryClient()` (fresh session + 2 clients) and then a second fresh session + 2 clients that replace the first pair**; Strands `RepositorySessionManager.__init__` → `read_session` (**1 `ListEvents`, 2 on a new session** via the legacy fallback) → `create_session` (**1 `CreateEvent`** on a new session). | 4 parses, M ×2–3 | 616–830 |
| `tools` | `filter_tools_extended`; gateway: `_expand_gateway_tool_ids` (executor + `asyncio.run`, `get_tool` per gateway id) and `get_gateway_client_if_enabled` (client object; started later by Strands); external MCP: capture contextvars, executor + `asyncio.run` → `load_external_tools`: `get_tool` per server, `create_external_mcp_client`, **`await client.load_tools()` per server, serially** = `MCPClient.start()` (a background thread with its own loop, HTTP `initialize`) + `tools/list`; OAuth pre-flight recovery; `extra_tools` appended. | C ×N, MCP ×servers | **2039** (62% of the build) with **one** server on dev — undecomposed |
| `hooks` | Eleven hooks constructed (no IO); a twelfth, `WebSearchDefaultsHook`, only while `WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED` is on. | — | 0 |
| `plugins` | Skills runtime (skill records if any), `build_tool_result_offloader`. | 0–1 | 13 |
| `finalize` (#1377 splits it into `strands_agent` + `finalize`) | `AgentFactory.create_agent`: `CountTokensBedrockModel` → Strands `BedrockModel` → **fresh `boto3.Session()` + `bedrock-runtime` client (another parse)**; `Agent(...)`: tool registry `process_tools` (MCP clients register as consumers; `load_tools` is a no-op because the pre-flight primed the cache); `AgentInitializedEvent` → `TurnBasedSessionManager.initialize` → SDK `read_agent` (**1–2 `ListEvents`**, skipped on a new session) → `list_messages` (**1 `ListEvents`, `MAX_FETCH_ALL`**) → converter → document-byte strip → sanitize → compaction (`_load_compaction_state`: **1 DynamoDB GSI read**; possibly `_retrieve_session_summaries`) → pairing repair. New session: `create_agent` `CreateEvent`. Then `_adopt_session_conversation`, snapshot stamping, cache insert. | 1 parse, M ×2–3, D ×1 | 194 |

Sum of a measured cold build: 3286ms of a 4131ms prelude. Everything in 2D runs
**serially on one thread**, and the two big network stages — the MCP pre-flight and the
Memory session read/restore — do not depend on each other.

---

## 3. What the map exposes

**F1. The largest cold number is still a black box (Read).** `agent_build.tools` is
2039ms with one external MCP server, and the preamble spec's PR-5 (split it) is not
started. PR #1377 adds `session_mgr_clients` and `strands_agent` marks but leaves `tools`
whole. Nothing below should be built on a guess about what is inside it: it may be the MCP
`initialize` handshake against a cold Lambda, the two thread-pool hops with fresh event
loops, TLS setup, or the per-tool catalog reads. PR-5 comes first.

**F2. The build parses the same service models four to seven times, and the warm-up
parses them into a session nobody on this path uses (Measured on a laptop, mechanism
Read).** `_discover_strategy_ids` builds a `MemoryClient` (2 parses); the SDK constructor
builds one (2 parses) and throws it away for a second pair (2 parses); `BedrockModel`
builds its own session (1 parse). Each parse is ~150ms on a laptop and client
construction on the container measured ~30× a laptop in the preamble spec. `warmup.py`
builds `bedrock-agentcore` and `bedrock-runtime` clients on the **default** session, which
none of those constructors use. PR #1377's `shared_clients` arm fixes the SDK's pair —
lazily, on the first build, so a first turn still pays two parses plus the strategy-id
call — and does not touch `_discover_strategy_ids` or `BedrockModel`.

**F3. The build is serial where it could overlap (Read).** `session_mgr` (network:
read/create session; ~0.6–0.8s) and `tools` (network: MCP pre-flight; ~2s) are
independent, and the restore in `finalize` (network: `read_agent` + `list_messages`) is
independent of both. On an agent turn the knowledge-base search (B8) is independent of the
build too. Today each waits for the previous one. PR #1377's off-loop arm moves the whole
serial build to a worker thread; it does not overlap any of these with each other.

**F4. Agent turns carry writes and duplicate reads on the critical path (Read).** B8
reads the META row twice more (PR-2's snapshot covers only the preamble), writes it once
in full, does a conditional write for `lastUsedAt` on every turn, and marks shares on
every non-owner turn — all awaited before the stream opens, and each constructing its own
DynamoDB resource. None of them changes what the model is told this turn.

**F5. Every turn fetches the whole session history a second time to count it (Read; cost Measured 2026-10-02, §5 P4).**
`StreamCoordinator._get_initial_message_count` prefers `session_manager.list_messages`
over the maintained `message_count`, "because metadata retrieval uses global indices across
all agents' messages" (voice + text). For a `TurnBasedSessionManager` that is one
`ListEvents` with `MAX_FETCH_ALL` on the head of **every** turn, cache hit or not, and its
cost grows with the conversation. It sits in the gap between `prepared` and the first
`thinking` that the agent-state-feedback epic observed and could not explain.

**F6. The clock stops at the agent (Read).** `turn_prelude` ends at C1. C2–C4 (inventory,
head-of-turn compaction re-read, the history count, LTM retrieval, the hooks) are between
`prepared` and `thinking` and no server-side number covers them; the persisted
`time_to_first_token` starts after them. A first token that moved because of C3 would be
invisible to every dashboard we have.

**F7. Per-tool catalog reads are paid once per build per tool, twice (Read).**
`get_freshness_hash` and `_register_external_mcp_tools` each do a `get_item` per enabled
tool (the first on a 10s TTL, the second uncached); `load_external_tools` and
`_expand_gateway_tool_ids` read again per server. The whole catalog is already in the 60s
`config_cache`. Small per read with a cached client, but it is N×4 round trips per cold
build and every one is `sync` inside `async`.

**F8. Three sync→async bridges, each a thread and a fresh event loop (Read).**
`_register_external_mcp_tools`, `_expand_gateway_tool_ids` and the external MCP load each
spin a `ThreadPoolExecutor` to `asyncio.run` a coroutine, because the constructor is
synchronous and the loop is busy. Correct, and the reason the build cannot be `await`ed
piecemeal today. Any restructuring of the build should collapse these into one deliberate
boundary rather than three incidental ones.

**F9. What V2 changes about all of the above (Read from the V2 spec; Hypothesis on
timing).** Under V2 the cold start (A3) drops to ~2s flat and *every* first turn is a
restore. Process-start work (A4) is paid once per snapshot. So: anything static that is
computed at start (strategy ids, parsed service models, imported modules) becomes free per
session if it finishes before the snapshot; anything that opens a connection at start is a
dead socket in every restore (§B2.3 of the V2 spec); anything time-bounded pre-populated at
start (TTL caches on a monotonic clock) is a stale read after restore. The idle-clock
origin in `runtime_health.py` is the known hazard. The prewarm-on-intent idea (§5a) is the
one lever that hides the build itself, and it is V2-only for cost reasons.

**F10. The route handler is where the ambiguity lives (Read).** Most of the "how does a
turn work" questions above were answered by reading a 2,200-line function whose phases are
separated by comments and whose two generators close over its locals. The path is *not*
badly designed — every stage has a reason and most have a spec — but it is not legible.
§7 starts on that.

---

## 4. PR #1377, assessed

**What it does well.** It measured on dev before proposing, found the real mechanism (the
SDK's double client construction), noticed that every conversation is its own Runtime
process (so laptop warm-process numbers do not transfer), wrote the decision rule before
the data, and shipped everything **off by default** behind one flag with an interleaved,
session-stratified A/B and a script that joins client and server timings. That is exactly
the discipline the preamble spec asked for. The instrumentation (`session_mgr_clients`,
`strands_agent`, `buildArm`, `processBuilds`, the experiment script) has no cost on the
control arm and should merge regardless of the arms' fate.

**Where it lands short, by component.**

*Shared clients (`memory_shared_clients_enabled`).* Right target (F2), incomplete fix:

- The shared session is created **lazily by the first build**, so the first turn of every
  conversation — the only turn the A/B is about — still pays two parses plus the
  strategy-id round trip. The session, its two clients, and `_discover_strategy_ids` belong
  in `warmup.py`, on the same daemon thread, so a first turn finds them built. On V2 that
  also puts them in the snapshot. (Build the *clients*; make no calls except the one
  strategy-id read, which is static config — see P2 for the V2 caveat.)
- It leaves `_discover_strategy_ids`'s own `MemoryClient` and `BedrockModel`'s fresh
  session alone. Both take a `boto3_session` / `boto_session` argument today (verified in
  the pinned SDKs), so the same shared session closes them with no monkeypatching.
- The mechanism — rebinding `MemoryClient` inside the SDK module, gated by a contextvar
  set for the duration of one constructor — is the only seam the SDK offers for the
  throwaway client, and the PR pins it with a test that fails if an upgrade stops going
  through it. Acceptable, but it is a workaround for a one-line upstream bug
  (`MemoryClient(region_name=region_name, boto3_session=boto_session)`). File that
  upstream; the rebinding should have an end date.

*Off-loop build (`agent_build_off_loop_enabled`).* This arm carries all of the PR's risk
(the integration lock, the singleton lock, consumer pins, process-wide build
serialization) and its stated payoff is the title landing before `prepared`. Two things
to be clear about:

- **Moving a synchronous build to a thread does not make it faster.** CPU-bound parts
  contend on the GIL; network-bound parts take the same time. By itself the arm cannot
  reduce TTFT, and the A/B's TTFT comparison will most likely read as noise.
- **What it actually buys is concurrency on the loop during the build**: the title
  (measured), `/ping` (never measured — today a 3s build blocks the health poll; nothing
  has failed because of it, and V2's platform may or may not be as tolerant), and — the
  valuable one — the ability to start an agent turn's knowledge-base search (and anything
  else independent) *before* the build and have it finish *during* it. The A/B as designed
  measures the title only, and on plain chat turns, so the arm's real value is not on the
  scorecard.

**Recommendation** (applied to #1377 on 2026-09-30; kept here as the record of why)**.**

1. Merge the instrumentation and the `shared_clients` arm now, amended so the shared
   session, its clients and the strategy ids are built at warm-up (P2). Keep the arm behind
   the flag until the dev A/B reads; the decision rule in the PR stands.
2. Keep the off-loop arm in the A/B, but decide it on the right question. Either extend the
   experiment to agent turns with a knowledge base and start the KB search ahead of the
   build (P3b, small), or accept the PR's own rule and expect to remove the arm and its
   MCP hardening. Do not ship the hardening for a title.
3. Do not let #1377 be the vehicle for F1/F3. Split `tools` first (P1); the overlap that
   actually shortens a cold build (P3a) is a different, smaller change inside the
   constructor, and it does not need any of the off-loop machinery.

---

## 5. The plan

Ordered so every change has a measured before and after. Each item names its V2 posture
because the migration is coming and nothing here should have to be undone for it.

### P0 — Land the measurement in #1377, run the A/B, decide `shared_clients`

Unchanged from the PR: `AGENT_BUILD_EXPERIMENT=ab` on the dev Runtime out of band,
`experiment_agent_build_arms.py --per-arm 15 --cleanup`, the decision rule in the spec.
Amend the arm per §4 before the run, or the first-turn number will understate it.

### P1 — Close the two measurement gaps (F1, F6)

**Status (2026-10-01): P1a shipped (#1396) and read on dev.** Sub-stages are
`agent_build.tools.{filter,gateway,mcp,extra}`. `tools.catalog` and
`tools.mcp_preflight` are not separate stages: both happen per server inside the one
executor hop, and a mark cannot be taken there, so `tools.mcp` times the hop and the
`mcpServers` log property carries each server's `{id, outcome, catalogMs, preflightMs,
totalMs}` (`outcome` ∈ `cached`, `loaded`, `recovered`, `dropped`, `skipped`, `error`).
`tools.mcp` minus the servers' `totalMs` is the hop's own thread and event-loop startup.
`groups` now sums every dotted prefix, so `agent_build.tools` and `AgentBuildToolsMs`
survive the split. The catalog lookups that classify external MCP ids happen earlier, in
`agent_build.registry`.

**Dev readout (2026-10-01, one cold first turn, `sharedSession: true`, `processBuilds: 1`).**
`agent_build.tools` was **62ms**, not the 2039ms §3 F1 was written against: `filter`,
`gateway` and `extra` 0, `mcp` 62 — the one server (`hello_world`) took 4ms of catalog
read and 54ms of pre-flight before being dropped on its standing 403, and the executor
hop's own startup was 3ms. Acceptance met: the sub-stages sum to the group exactly and
one owns all of it. The 2039ms most likely predates P2's shared session (a cold build
parsed service models several times over), but it was never decomposed, so that is a
Hypothesis. **Caveat:** dev's only MCP server fails fast, so a cold `initialize` +
`tools/list` against a *working* server is still unmeasured; 62ms is a floor for that
case, not a typical value. The rest of that turn, for scale: prelude 1337ms = preamble
464 (`skills` 179, `quota` 145, `files` 77) + `rag` 67 + route `tools` 220 +
`agent_build` 577 (`session_mgr` 219, `finalize` 102, `prompt` 87, `registry` 64, `tools`
62, `plugins` 31).

*P1a. Split `agent_build.tools`* (the preamble spec's PR-5) into `tools.filter`,
`tools.catalog` (the per-tool reads), `tools.gateway`, `tools.mcp_preflight` and
`tools.extra`, with `groups.agent_build` still summing. Marks are taken on the calling
thread around each executor hop, never inside it (contextvars do not cross the pool). Add a
per-server `ms` list as a log property of the MCP stage so one slow server is
distinguishable from many.

**Status (2026-10-01): P1b shipped (#1397) and read on dev** (readout below). The clock is the same
`TurnPrelude`, passed to `ChatAgent.stream_async(turn_clock=...)` and on to the
coordinator. Stages after `turn_prelude`: `head_of_turn.handoff` (the route's generator
wiring, the `prepared` frame, quota warnings, the prompt build), `head_of_turn.compaction`
(compaction re-read, document offload, the per-turn resets), `head_of_turn.history_count`
(the `ListEvents` of F5), `head_of_turn.rest`, then `pre_model` and `model`. The boundary
between those two is `AgentStatusHook.first_model_call_at`, a `perf_counter()` stamp at
the turn's first `BeforeModelCallEvent` (stamped whether or not narration is on), closed
on the clock with `mark_at`. `ContextAttributionHook` is registered before the status hook
and so counts as `pre_model`; census, ledger and fingerprint are after it and count as
`model`. Without a stamp the gap is reported whole, as `pre_model_and_model`. "First
token" is the first model output of any kind — text, reasoning, or a tool call's first
block — since a tool-first turn's first visible output is the tool call.

Two departures from the text below. The numbers ride a **second line**,
`turn_first_token` (joined to `turn_prelude` by `sessionId`, carrying `firstTokenMs`,
`preludeTotalMs` and only the post-prelude stages), rather than the first line held
until a token: a held line is lost on every turn that never produces a token (an error,
a Stop, an interrupt), which are the turns most worth reading. And the line and its EMF
record (`FirstTokenMs`, `HeadOfTurnMs`, `PreModelMs`, `ModelMs`, …) are written on the
coordinator's next pass, **after** the first token has been yielded — a log write in
front of the token would be the latency being measured.

**Dev readout (2026-10-01, Haiku 4.5, one new conversation: cold first turn A, warm second
turn B).** Client columns are a passive `fetch` wrapper in the in-app browser (send →
first `content_block` frame). The server's first-token time is the sum of the stages:
#1397 read `firstTokenMs` at emit time, one event late, and overstated it by 131ms and
182ms here — fixed in the follow-up to read it at the `model` mark.

| | A (cold) | B (warm) |
|---|---|---|
| prelude (`turn_prelude.totalMs`) | 1263 | 229 |
| `head_of_turn` (handoff / compaction / history_count) | 157 (4 / 67 / 86) | 83 (4 / 5 / 74) |
| `pre_model` | 664 | 450 |
| `model` | 942 | 925 |
| **server first token** | **3026** | **1687** |
| client send → first content frame | 4264 | 2119 |
| hop (client − server: app-api, Runtime routing, cold start) | 1238 | 432 |

What `pre_model` is, from the runtime log on turn B — three network calls **in series**:
the user message's `CreateEvent` (~110ms), a second `CreateEvent` the Memory SDK logs as
`Created agent: default … with event` after every message (~107ms), then the two LTM
`RetrieveMemoryRecords` (~230ms warm, ~454ms cold, the namespaces finishing ~117ms apart
on the cold turn). LTM retrieval needs only the user's text, not either write, so the
writes and the retrieval need not be serial. `pre_model` is the largest stage we own on a
warm turn (450 of 1687ms), and it is paid on **every** turn, cold or warm.

`history_count` is 74–86ms on a two-message conversation (one `ListEvents` page). It grows
with history: ~2.25ms per stored event plus a step per 100-event page, ~390ms at 100+
events (measured 2026-10-02, §5 P4). `model` (~930ms) is Bedrock's own time to first token on a ~13k-token
prefix and is not ours to move here.

*P1b. Extend the clock to the first token.* Add `head_of_turn` (C3: compaction re-read,
history count, offload) and `pre_model` (C4: LTM retrieval + hooks, up to the model call)
marks, recorded by the coordinator on the same `TurnPrelude` (thread it through
`stream_async` like `turn_started_at` already is), and stamp `firstTokenMs` from handler
entry on the emitted line. `PreludeTotalMs` stays what it is; the new number is
`FirstTokenMs`. This is what makes P4/P5 provable.

*Tests.* `test_turn_timing.py`: new marks render, group sums hold, metric names derive.
Cost: perf_counter calls only. V2: none.

### P2 — Warm the right things, once (F2)

**Status (2026-09-30): built in PR #1377 as narrowed** — the off-loop arm was withdrawn, the shared session lives in `apis/shared/aws_clients.py`, warm-up builds its three clients and primes the strategy ids unconditionally, and the SDK session manager, `_discover_strategy_ids` and `BedrockModel` all take it on the `shared_clients` arm. The strategy-id cache is keyed by arm so control's first turn is unchanged. What remains of P2 is P0: the dev A/B decides whether the arm ships default-on.

- One process-wide `boto3.Session` in `apis/shared/aws_clients.py` (it already owns the
  client cache); warm-up builds `bedrock-agentcore`, `bedrock-agentcore-control` and
  `bedrock-runtime` clients on **it**.
- `SessionFactory` hands that session to the SDK (`boto_session=`), to
  `_discover_strategy_ids` (`MemoryClient(boto3_session=)`), and `ModelConfig.to_bedrock_config`
  passes it to `BedrockModel` (`boto_session=`; drop `region_name` when doing so — Strands
  rejects both). The `_SharedSessionMemoryClient` rebinding from #1377 covers the SDK's
  throwaway client until upstream takes the one-line fix.
- Warm-up calls `_discover_strategy_ids` once. It is a control-plane read of static
  configuration; on V2 that puts the ids in the snapshot. **Caveat:** it opens a
  connection. Either accept that the pool may hold one idle socket at snapshot time
  (botocore retries connection errors on this idempotent call), or take the ids from the
  environment instead — the memory construct could export them, but `CfnMemory` exposes no
  strategy-id attributes today, so that is a CDK custom resource, not a one-liner. Start
  with the warm-up call and watch the first restore's logs.
- Expected: `session_mgr` drops by the four parses it no longer does; `finalize` by one.
  Laptop arithmetic says ~0.6–0.9s of a fresh process's first build; the container ratio is
  unknown until measured. Warm turns: nothing (the agent is cached).

*Tests.* Warm-up builds each client once on the shared session (patch `boto3.Session`);
the factory passes the shared session (assert on the SDK ctor kwargs); `BedrockModel`
receives `boto_session` and no `region_name`; `reset_cached_clients` also resets the
session (the moto trap). V2: **positive** — all of it is snapshot-friendly, except the one
connection, which is the thing to watch.

### P3 — Overlap the build's independent IO (F3) — the real cold-turn lever

**Re-sized 2026-10-01 by the P1a readout: do not build P3a as written.** It was sized as
`max(2039, 830)` instead of `2039 + 830`. Measured on dev with P2 shipped, `tools` is 62ms
and `session_mgr` 219ms, so overlapping them saves at most ~60ms, and less once the second
thread's startup is paid. It returns only if a dev turn against a *working* MCP server
shows `tools.mcp` in the hundreds of milliseconds, or a deployment carries several
servers. P3b is unaffected, and is sized by `rag` on a KB agent's first turn. The next
decision should be made on P1b's `FirstTokenMs` breakdown, not on the build.

**That condition is now met (dev, 2026-10-02).** The first turn of a KB agent carrying two
external MCP servers (both Lambda function URLs, OIDC-forwarded) spent `turn_prelude.totalMs`
24276ms, of which `agent_build.tools.mcp` was **21543ms**: `mcpServers` =
`student_myboisestate` pre-flight 9462ms, then `class_search` 12058ms, `outcome: loaded`
for both. Nearly all of each is the first `initialize` POST (9.2s and 11.8s to its 200);
the requests after it took ~100–130ms, which reads as a Lambda cold start on an idle dev
environment (Hypothesis — prod traffic may keep them warm). `session_mgr` was 57ms, so
P3a *as written* (session manager ‖ tools) still buys nothing; the lever is its second
half — **load the per-server pre-flights concurrently**, merged in catalog order. On this
turn that is `max(9474, 12066)` instead of the sum, ~9.5s. Lambda warmth (provisioned
concurrency or a keep-warm on the servers we own) addresses the remaining ~12s and is a
separate, cost-bearing decision. `rag` on the same turn was 1576ms (P3b's size).

**Shipped (#1406) and read on dev (2026-10-02, runtime v521, image `817330dcd50b7bbd`).**
`ExternalMCPIntegration.load_external_tools` now builds each server in its own coroutine
(`_load_server`) and, with more than one, gathers them with each pre-flight on a worker
thread (`_preflight(off_loop=True)` → `asyncio.to_thread(asyncio.run, client.load_tools())`).
A plain `gather` would not have overlapped anything: Strands' `MCPClient.load_tools()` is
a coroutine whose body calls the synchronous `start()`, which blocks on the `initialize`
handshake. `gather` returns in input order, so clients — and the tool order in
`toolConfig` — are in catalog order; a lone server keeps the inline call. Kill switch
`MCP_PARALLEL_PREFLIGHT_ENABLED` (runtime-only, default on). Same agent, new conversation
each time:

| | `student_myboisestate` | `class_search` | sum | **`tools.mcp`** | `turn_prelude.totalMs` |
|---|---|---|---|---|---|
| before (serial), cold, 15:27 | 9474 | 12066 | 21540 | 21543 | 24276 |
| after, cold (~50 min idle), 16:18 | 2313 | 1894 | 4207 | **2316** | 4909 |
| after, warm, 16:21 | 384 | 464 | 848 | **473** | 2986 |

`tools.mcp` now tracks the slowest server, not the sum: ~1.9s saved on the cold sample and
~375ms warm. The servers were nowhere near as cold the second time (2.3s and 1.9s against
9.5s and 12s), so the 21.5s → 2.3s drop is mostly that; the part this change owns is the
sum-to-max gap, which on the first readout's numbers would have been ~9.5s. Both builds
produced the same `toolConfigHash` (`b12c22b73956…`) and `systemPromptHash`, so tool order
did not move. The cold turn called `search_classes` three times and answered from it.
With MCP loading reduced to the slowest server, `rag` (1404–1485ms) is now the largest
stage on this agent's first turn — P3b's case.

*MCP negotiation on the 2.x SDK (2026-10-17).* Since `mcp` 2.1.1 each `start()` negotiates
with `negotiate_auto`: a `server/discover` probe, then `initialize` if the server rejects
it. A 2026-07-28 server (GitHub) answers the probe and needs nothing else. A legacy one
pays one extra POST per connect: `mcp.excalidraw.com` went from 201ms to 325ms p50.
`mcp_apps._UIExtensionClientSession` removes that after the first connect per process. A
rejected probe followed by a good handshake marks the URL legacy for an hour
(`mcp_transport.remember_legacy_server`), and later connects skip the probe: 205ms p50,
back to 1.30 parity. A 5xx or timed-out probe is not a verdict. Only a cache-miss build
connects at all, so a cache hit pays none of this.

*P3a. Inside the constructor, no async plumbing.* In `BaseAgent.__init__`, `session_mgr`
and `tools` do not depend on each other (hooks, which take the session manager, are built
after both). Run them on two threads of one `ThreadPoolExecutor` and join — the same
mechanism the MCP load already uses, applied one level up. Tool order stays deterministic
(one thread builds one list). Marks: take `agent_build.session_mgr_ms` and
`agent_build.tools_ms` as properties from each thread's own clock and one wall-time stage
`agent_build.parallel` on the calling thread, so the sum-of-stages invariant the
unaccounted-time widget depends on still holds. Expected on the measured cold build:
`max(2039, 830)` instead of `2039 + 830`, roughly **−0.8s**. Then, if P1a shows the MCP
pre-flight is the bulk of `tools`, the per-server loads run on the pool too, merged in
catalog order (the preamble spec's warning: the *merge* must be deterministic because tool
order is the prompt-cache prefix).

The restore (`initialize`, inside `Agent(...)`) can join the overlap later by prefetching
its three `ListEvents` on a third thread and handing the SDK the results for the one
`initialize` that follows; that is a second step, after P3a is measured.

*P3b. On agent turns, start the knowledge-base search before the build.* The build closure
does not read `context_chunks`; only the stream does, when it composes `final_message`.
Submit the search to a thread before the deferred build starts and await its future in
`stream_with_quota_warning`. This is the overlap #1377's off-loop arm would enable "for
free"; without that arm it needs the search to be on a thread, which it can be. Keep
citations and augmentation byte-identical (order of chunks, cap) — they land in the
persisted user message, which is the cacheable prefix on every later turn.

**Shipped (#1411) and read on dev (2026-10-02, runtime v524, image `7ec07e0050354291`).**
The search is not on a thread of its own: it schedules loop-bound work (the managed
backend's shadow read, the observation, the activity touch), so a private event loop would
cut those off. It runs as an `asyncio` task (`_search_and_augment`) started where it used
to be awaited, and `_guarded_stream` awaits it after the build and before `turn_prelude`
is emitted (new stage `rag_wait`). The classic backend's `QueryVectors` used to run
synchronously on the loop, which a cold build holds; it now goes out with the embedding
on one worker thread, on a module-cached client (the kb-sync and rag-ingestion images do
not ship `aws_clients`). Kill switch `KB_SEARCH_AHEAD_ENABLED`. Same agent and prompts as
the #1406 readout, new conversations:

| | `rag` | `rag_wait` | `turn_prelude.totalMs` |
|---|---|---|---|
| cold, before → after | 1485 → **993** | — → 128 | 4909 → **4662** |
| warm, before → after | 1404 → **955** | — → 116 | 2986 → **2544** |

About 330–360ms net. The stored augmented user message is byte-identical before and after
for both prompts (SHA-256 match), and both turns streamed the same 5 citations. The
residual ~120ms `rag_wait` is post-search work that runs back on the loop and so waits for
the build: the document-status filter (`_filter_chunks_by_document_status`, a DynamoDB
lookup per source document) and `resolve_context_cap`'s record read. Moving both into the
worker is a small follow-up.

**Managed engine (dev, 2026-10-02 evening, runtime v525).** The readout above is the
classic engine. On a managed knowledge base (an agent with 5 documents,
`retrievalEngine: managed`) the search itself is far slower — `Retrieve` took ~3.6s on a
cold first turn and ~2.3s on a warm one — and #1411 hid all of it behind the build
(`rag_wait` 128 / 119ms; build 3297 / 2045ms), so the overlap is worth ~2–3.5s on a managed
agent's first turn against ~0.35s on classic. The stored augmented message was identical
across both conversations and equal to a local recompute from a direct managed search
(managed cap 8,000, 6,876 chars). **A follow-up turn exposes it:** with the agent cached the
build is ~36ms, and `rag_wait` was 786ms of a 1,254ms `turn_prelude` — the largest stage on
a managed agent's follow-up turns. Why `Retrieve` takes 1–3.6s is being investigated
separately.

**Follow-up built (2026-10-02): the post-search reads move off the loop.** The facade now
runs the backend search and `_filter_chunks_by_document_status` together on one worker
thread with a private event loop (`_search_then_filter`; `legacy_ms` still times the
search alone, for the dual-read comparison). Everything that schedules onto the caller's
loop — the dual-read observational read, the observation, the activity touch — stays on
it. The cap is read by `asyncio.to_thread(resolve_context_cap, …)` started alongside the
search. A side effect pinned by `test_kb_dual_read.py`: with legacy awaited on a worker,
the observational managed read now *starts* before a failing legacy search returns, as it
always did against a real (thread-hopping) search; it is still cancelled and never
finishes. Expected: `rag_wait` ≈ 0 on a cold first turn (from ~120ms); on a cached-agent
follow-up turn the filter's ~60ms overlaps nothing and remains.

*P3c. The managed KB search, decomposed (dev, 2026-10-02, runtime v525).* On a managed
agent's **follow-up** turn the build is ~36ms, so the search is no longer hidden:
`rag_wait` 786ms of a 1254ms `turn_prelude`. The Runtime's botocore spans (log group
`aws/spans`, exact in-region durations) split the ~896ms search as:

| step | runs on | ms |
|---|---|---|
| `load_record` — KB_Record `GetItem`, fresh `boto3.resource` | loop | 51 |
| `ManagedKbBackend._locate` — **the same row again**, fresh resource | thread | 56 (+11 construct) |
| `Retrieve` | thread | **660** |
| status filter — first `GetItem` on a fresh resource, then 3 at ~3ms | loop | 56 (+9) |
| `resolve_context_cap` — **the same row a third time**, fresh resource | loop | 42 (+8) |

`Retrieve` is the managed engine's own cost (in-region 627/660/946ms; from a laptop p50
~500ms over a ~106ms round-trip floor; the `MANAGED` reranker is ~50–130ms of it, and is
kept — it is what separates the scores the 8,000-character cap relies on;
`numberOfResults`, idle gaps and repeated queries change nothing). The other ~230ms is
ours: one row read three times, every read on a new resource, each paying ~45–55ms for its
first request against ~4ms on a reused one. Classic turns show the same three reads
(~55/54/46ms). **The 2.3–3.6s first-turn figures above were not `Retrieve`:** the spans put
it at 627ms (cold) and 946ms (warm), ending in under a second; the coroutine then waited for
a lone MCP server's pre-flight, which runs inline on the loop (1.5–2.8s), and the log line
measured that wait.

**Fix (built on top of the off-loop follow-up).** The facade reads the KB_Record once and
hands it across the seam (`search(..., record=)`, so the managed backend takes `awsKbId`
from it; `_search_then_filter` passes it through on its worker) and returns the cap with
the results (`search_assistant_knowledgebase_with_cap`), so the separate cap-read worker
is gone. The record read and the status lookups go through the process-cached
`aws_clients` table, on one shared connection pool. The augmented message is unchanged —
the cap comes from the same record. Expected on a follow-up turn, where the off-loop move
overlaps nothing: ~215ms off `rag_wait` (one record read instead of three, and warm
connections for the read and the filter; classic loses ~150ms). On a cold first turn the
off-loop move already took the tail to ≈0. Next lever on follow-ups: start the search right
after the access check (~170ms; today it waits on `bump_last_used_at`, model/role
resolution and the session-metadata writes that hold the loop).

**Shipped (#1416) and read on dev (2026-10-03, runtime v528, image `cfc37a32688c`).** Same
managed agent, two new conversations of three turns each (the first-turn prompt, then two
follow-ups with the agent cached). The spans show the mechanism exactly as built, on every
follow-up: **one** KB_Record `GetItem` per search at 3.7–4.7ms, `Retrieve` starting ~6ms
after it (no `_locate` read), the status filter at 3.3–4.4ms per document, and no cap read.
Our DynamoDB time around `Retrieve` went from ~180ms to ~20ms. Raw `rag_wait` did not fall,
because `Retrieve` ran slower in this sample than in the single #1415 sample; normalised by
`Retrieve`, the follow-up `rag_wait` lost ~100ms against #1415 and ~135ms against v525:

| follow-up turn | `Retrieve` | `rag_wait` | `rag_wait` − `Retrieve` |
|---|---|---|---|
| v525 (before #1415), n=1 | 660 | 786 | +126 |
| v526 (#1415), n=1 | 445 | 535 | +90 |
| v528 (#1416), n=4 | 539 / 585 / 539 / 645 | 626 / 568 / 532 / 633 | −7 / −17 / −7 / −12 |

The estimate of ~215ms was against v525 and counted savings #1415 had already taken, plus
reads that overlapped the tools and build stages anyway. A managed follow-up's `rag_wait`
is now `Retrieve` itself, minus the little of it that overlaps the cached build: what is
left is the managed engine's own cost, which varies by ±100ms call to call (445–660ms
across these samples). First turns: `rag_wait` 4 / 4ms (≈0 since #1415). The stored
augmented user messages are byte-identical to the pre-change conversations: first turn
`adf20dfe881a…` (6,876 chars) and the holistic-rubric follow-up `042ecda2411c…` (6,728)
match the v525 and v526 conversations exactly, and the third turn matches across both new
conversations; every turn streamed 5 citations. The kb-migration dispatcher ran on the new
image with no import errors; the other KB Lambdas had not been invoked at readout time.

*P3b′. Full-context knowledge bases (`ASSISTANT_KB_FULL_CONTEXT_ENABLED`, default off).* When
the flag is on, an agent turn also starts `load_full_kb_context` next to the KB search: one
`Query` for the assistant's `DOC#` rows on every turn (never cached, so a deleted document
leaves at once), and on a conversation's first turn the parallel `GetObject`s and text parse of
a knowledge base that fits the 50,000-token budget (per-document text is cached in process by
everything that changes with its bytes). Unlike the search, the build has to wait for it, because
the block goes into the system prompt: `_build_main_agent` awaits it first, and new stage
`agent_build.kb_full_context` is what was left once everything ahead of the build was done.
Locally the parse is ~3ms for a 345K-character `.docx` and the render 0.3ms for a ~50K-token block;
the network half is unmeasured. Expected on dev: ≈0 on a follow-up (the `Query` overlaps the
`tools` stage), and on a first turn at most the downloads less that same window. Read
`agent_build.kb_full_context` on dev before turning it on anywhere else.

*P3b″. Project file readiness (`PROJECT_FILE_READINESS_ENABLED`, default off; written to the Runtime only while on; on in dev and, from 1.39.0, prod).* A Shared
Project harness turn (not a resume or continuation) also starts `load_file_status_note` (`apis/shared/assistants/kb_readiness.py`) at the
project gate, beside the member note: one `Query` for the harness's `DOC#` rows, run in a
thread. It is awaited only at message assembly in the stream, after the agent build, so its
round trip overlaps the KB search and the build and adds nothing before the first token unless
the `Query` outlasts both. Its result is a `<project_files_status>` block appended to the user
message, or nothing when every file is ready; it never reaches the system prompt or
`toolConfig`. It reads the rows separately from `load_full_kb_context`, which costs a second
small `Query` on project turns while both flags are on; sharing one listing would couple the
two loaders for no measurable gain.

*P3b‴. The conversation's on-demand set (unified-attachment-delivery phase 5, under
`ATTACHMENT_PLAN_ENABLED` with the attachments KB on).* Every turn whose message is composed
(not a brief, a resume or a continuation) starts `_start_session_files_read` just before B4:
one `SessionIndex` `Query` for the conversation's READY file rows, run in a worker thread
(`list_session_files_sync` via `asyncio.to_thread`; the async wrapper would block the loop).
It is awaited only in C2, at attachment guidance (`_plan_conversation_set`), so it overlaps
B4's S3 fetches, model resolution and the agent build. The planner (`plan_conversation`) then
judges the rows in memory and may add one steering line to the user message. The await's wait
is logged as `attachment conversation set: … wait_ms=`. Expected on dev: ≈0, since the `Query`
is one round trip and the window it overlaps is the whole preamble. Read that log line on dev
before turning the profile on anywhere else.

*Tests.* P3a: a fake session factory and a fake tool loader that each sleep; assert the
build's wall time is the max not the sum, that `tools` order is unchanged across runs
(`test_prompt_cache_determinism.py` already pins order), and that a failure in either thread
surfaces as the build's exception with the other thread joined (no orphaned MCP client:
`consumer_pin` semantics from #1377 apply here too). P3b: the KB search is started before
`preparing` is emitted and its result reaches `final_message` unchanged; a failed search
still yields the unaugmented message (today's fail-open). Dev: fetch-tee harness, first
turn with an MCP tool enabled and a KB agent; compare `agent_build` group and
`FirstTokenMs` before/after. V2: neutral — threads, no sockets at start.

### P4 — Take the bookkeeping off the critical path (F4, F5, F7)

*P4a. Overlap the long-term-memory lookup with the message writes (shipped #1400, read
on dev 2026-10-01).*

**Dev readout (2026-10-01, Haiku 4.5, one new conversation: cold first turn A, warm second
turn B; same recipe as the P1b readout, with #1398 reading `firstTokenMs` at the `model`
mark).** Before is the P1b readout corrected by #1398 (its stage sums).

| | A (cold) before → after | B (warm) before → after |
|---|---|---|
| `pre_model` | 664 → **352** | 450 → **270** |
| prefetch `waitedMs` / `lookupMs` | — / 338 | — / 268 |
| `head_of_turn` (handoff / compaction / history_count) | 157 → 118 (5 / 56 / 57) | 83 → 93 (6 / 4 / 83) |
| `model` | 942 → 810 | 925 → 867 |
| **server first token** | **3026 → 2589** | **1687 → 1451** |
| client send → first content frame | 4264 → 4543 | 2119 → 1898 |

`pre_model` fell by about the lookup it stopped waiting for. On the warm turn the lookup
finished inside the two writes (`waitedMs=0`), so what is left of `pre_model` is the
SDK's two `CreateEvent`s — the user message's (~110–170ms) and `sync_agent`'s (~100ms,
see *Not done here*). On the cold turn the lookup outlasted the writes by 141ms. The cold
client number rose on one sample while the server number fell 437ms; the difference is
the hop and the prelude (1263 → 1307), which this change does not touch. `firstTokenMs`
now equals the stage sums to within 2ms. Byte check, in AgentCore Memory `ListEvents`:
the persisted user messages carry one block and no `<user_context>`, while the cold turn
inserted three records into the live message — the persisted/live split is unchanged.

The P1b readout found `pre_model` — the largest stage we own on a warm turn, 450 of
1687ms, and paid on every turn — to be three network calls in series, all on
`MessageAddedEvent` for the user's message: the SDK's persist callback (`append_message`'s
`CreateEvent`, ~110ms, then `sync_agent`'s `CreateEvent`, ~107ms) and then
`retrieve_customer_context` (two `RetrieveMemoryRecords`, ~230ms warm, ~454ms cold).
The lookup needs only the user's text, not either write.

*The constraint that shapes it.* `retrieve_customer_context` prepends a `<user_context>`
block to the **live** user message, after the persist callback has written that message.
So the persisted message — what restore rebuilds history from on a rebuilt agent — has no
context block, and the live one does. That split is load-bearing for the prompt-cache
contract (restored history must be byte-stable), so running the two callbacks
concurrently is wrong: the insert could land while `append_message` is serializing the
same dict on its worker thread, and a context block would reach Memory on some turns and
not others.

*What it does instead.* `TurnBasedSessionManager.register_hooks` registers one sync
`MessageAddedEvent` callback **before** delegating to the SDK. Strands runs a hook's
callbacks one at a time in registration order (`invoke_callbacks_async`), so it runs
first: it checks the same eligibility the lookup does (last message is a user message
whose first block is text, retrieval configured, session not cancelled), snapshots the
query string, submits `_fetch_customer_context(query)` to a small process-wide pool and
returns. The SDK's persist callback then runs exactly as before. When the SDK calls
`retrieve_customer_context` — still after the persist — it takes the prefetched future
(only if it was started for this same message object; otherwise it fetches inline, as
before), waits for it, and inserts the block. Only the network round trip moves; the
insert happens at the same point in the sequence, so the persisted bytes and the live
bytes are what they were. Expected: `pre_model` falls by about `min(writes, lookup)` —
~200ms warm, more cold.

*Kill switch:* `MEMORY_RETRIEVAL_PREFETCH_ENABLED` (default on; only `"false"`
disables), runtime-only like `AGENT_BUILD_SHARED_SESSION_ENABLED`. Off, nothing is
prefetched and the lookup runs inline in `retrieve_customer_context`, as before.

*Tests.* Through a real Strands `HookRegistry` with the SDK's own async-mode wiring: the
lookup starts before `append_message` returns, the message `append_message` serialized
carries no context block while the live message does, and the result is byte-identical to
the switch-off path. Plus: prefetch is skipped for assistant and tool-result messages; a
prefetch for a different message is never applied; a failed or slow prefetch leaves the
turn without context rather than failing it. *Measure:* `pre_model` on a warm and a cold
dev turn against the P1b readout, and the `memory retrieval prefetch` line's `waitedMs`
(0 means the lookup finished inside the writes).

*Not done here:* `sync_agent` after every message is the SDK writing agent state that its
`AfterInvocationEvent` callback writes again at the end of the turn. Skipping the
per-message write would save ~107ms more, but it changes what the SDK persists if a turn
dies mid-way; it needs its own look.

- **`_get_initial_message_count`:** use the maintained `message_count` and drop the
  `ListEvents`. The global-index concern it cites is for mixed voice+text sessions; verify
  with `get_messages_from_cloud` whether the index still needs to be global (voice writes
  under a different agent id) and, if it does, count once at `initialize` and keep the
  count maintained rather than refetching the history every turn.

  **Measured (2026-10-02, dev, image `815293d3a627d57e`).** One disposable conversation
  (`exp-histcount-…`, Haiku 4.5, no tools) driven headless to 60 short plain turns, three
  seconds apart, every turn warm after the first; `head_of_turn.history_count` from each
  turn's `turn_first_token` line, against the events stored before that turn. A plain
  turn stores two events (user + assistant), ~0.5 KB each, so 50 turns is the first
  two-page read.

  | Events before the turn | Turns | `history_count` median (min–max) | share of `firstTokenMs` | share of what we own (`firstTokenMs` − `model`) |
  |---|---|---|---|---|
  | 0 (cold first turn) | 1 | 59 | 3% | 4% |
  | 1–19 | 8 | 92 (72–112) | 8% | 17% |
  | 20–39 | 10 | 120 (104–171) | 10% | 23% |
  | 40–59 | 10 | 167 (151–204) | 14% | 30% |
  | 60–79 | 10 | 219 (187–246) | 17% | 35% |
  | 80–99 | 10 | 266 (232–323) | 19% | 40% |
  | 100–122 (two pages) | 11 | **388** (363–450) | **26%** | **49%** |

  On one page it fits ~62ms + 2.25ms per event; the second page adds a round trip
  (~80ms above the per-event trend). It draws level with `pre_model` (~210–300ms here,
  flat) at ~60–79 events and passes it after that, which makes it the largest stage we own
  on any longer warm turn — and the only one that grows. **These are the cheap events.** The read pulls every payload
  (`includePayloads=True`) and converts them all for a `len()`, so bytes count too: a
  read-only replay of the same call from a laptop against 40 existing dev conversations
  took 150ms at 25 events / 30 KB, 300ms at 83 events / 206 KB, and 419ms at 50 events /
  2.6 MB (a document conversation). Tool turns store more events per turn than chat.

  **Recommendation: build it next.** The fix is to stop reading the history to count it — no change
  to anything the model sees, so the cacheable prefix is untouched. What the count feeds
  is the message index for per-message metadata (`message_index=initial_message_count`
  and the `+ 2*i + 1` arithmetic in the coordinator), so the open question is still the
  one above: whether that index must be global across voice and text agents. Verify it
  against `get_messages_from_cloud` before choosing between the maintained count and a
  count taken once at `initialize`; either removes the read from every warm turn.
  *Accept if:* `head_of_turn.history_count` ≈ 0 on a 100-event conversation, and the
  per-message metadata (cost, latency, citations) still lands on the right message after
  reload in a text-only and a mixed voice+text session.

  **Shipped (#1403) and read on dev (2026-10-02, runtime v519, image `86e94164a788488e`).**
  The count is the same global read, started on a worker at the head of the turn
  (`HistoryCount`, `agents/main_agent/streaming/history_count.py`) and counting only
  messages whose `created_at` precedes that instant; the displayText hook, the artifact
  anchor, the end-of-turn metadata and the interruption persistence each await it where
  they use it. The maintained per-instance `message_count` was rejected for the reason
  above it — the voice, `@`-mention and synthetic-message writers make it stale. Kill
  switch `HISTORY_COUNT_PREFETCH_ENABLED` (runtime-only, default on). Same recipe as the
  measurement: 15 more turns on the same conversation, 10 on a fresh one.

  | | `history_count` | `firstTokenMs` | what we own (`firstTokenMs` − `model`) | `pre_model` |
  |---|---|---|---|---|
  | before, 100–122 events (n=11) | 388 | 1560 | 791 | 225 |
  | after, 122–150 events (n=14) | **0** | **1092** | **395** | 236 |
  | after, fresh conversation (n=9) | 0 | 1043 | 403 | 229 |

  A 150-event conversation now costs what a fresh one does. The read itself still runs
  (`lookupMs` 409–635 on the long conversation, 62–109 on the fresh one — it now overlaps
  the writes and the model call), and `waitedMs` was 0 on all 25 turns. *Correctness:*
  every `count=` equalled the messages stored before the turn (120, 122, … 148; 0, 2, …
  18), although each read ran long past that turn's user-message write — the cutoff is
  doing the work. A read-only replay of the `GET /messages` join on both conversations put
  every cost row on an assistant message, none on a user message, none past the end of the
  history. *Augmented path:* two turns on a KB agent stored `displayText` at append time on
  user messages 0 and 2 with `waitedMs=0`, and the reload shows it on exactly those
  messages. Still unexercised: a mixed voice+text session.
- **The agent-binding history check (found 2026-10-02, fixed in this change).** On an
  agent conversation's first turn and on every `@`-mention, `_session_has_messages`
  asks whether the thread already has messages. It called `get_messages(limit=1)`, which
  reads the whole history plus metadata, interrupts, UI resources and tool summaries and
  then keeps one message: ~540ms of `rag` on a new conversation on dev, growing with
  history. Constructing the `AgentCoreMemorySessionManager` behind it also wrote a
  `SESSION` event as a side effect. Now `session_has_messages`
  (`apis/shared/sessions/messages.py`) is one `ListEvents` — `maxResults=1`, no payloads,
  `filter.eventMetadata` `stateType NOT_EXISTS` (the SDK tags its SESSION/AGENT records
  with that reserved key, and messages carry none). Read-only on dev: 91ms median, 108ms
  p90; the same answer as the old semantics on 42 sampled conversations, and False on all
  14 conversations that hold only a `SESSION` record. Fails open on a failed read, as the
  old path effectively did.

  **Shipped (#1413) and read on dev (2026-10-02, runtime v525).** A new conversation's
  first agent turn spent `rag` **571ms**, against 955–993ms after #1411 and 1,404–1,485ms
  before either. `Created session` is now logged after the stream opened (during the
  build), not before the assistant load. The binding rules held on real data: a second turn
  on the same agent continued; a different agent in the same thread was refused ("Attempted
  to change assistant mid-session", 400); an agent onto a plain thread with history was
  refused ("Attempted to attach assistant to session with existing messages", 400) — the
  check's *True* path.
- **B8 writes:** `mark_share_as_interacted`, `bump_last_used_at` + `resume_inactive_policies`,
  and the binding persistence `store_session_metadata` become fire-and-forget tasks (strong
  references held, like `_pending_title_writes`) or move to the coordinator's post-stream
  metadata write. Validation stays where it is. The binding write in particular must still
  land before the *next* turn's validation reads it; post-stream is early enough.
- **B8 reads:** thread `session_meta` (PR-2's snapshot) into the assistant block's two
  `get_session_metadata` calls; convert `assistants/service.py`'s 14 resource constructions
  to `get_dynamodb_table`.
- **Catalog reads:** `get_tool` served from the `config_cache` snapshot inside its TTL,
  falling through to `get_item` on a miss. Removes N×4 round trips per cold build.

*Tests.* Each deferred write still happens exactly once per turn and after `done` at the
latest (patch the repository, assert call order against the frames); a turn that errors
before the stream still binds; the snapshot-threaded reads behave as PR-2's did
(`test_a_snapshot_with_no_row_is_an_answer_not_a_cache_miss` pattern). V2: neutral.

### P5 — Runtime V2 track (F9)

In the order the V2 spec gives, with two additions from this map:

1. Deploy-script fix (B1: `platformVersion` in `ALLOWED`, post-update assert, CLI check).
2. Explicit `PlatformVersion` flag in CDK, always set.
3. Idle-clock re-stamp in `runtime_health.py` (B2.1) — plus **an audit of every
   `time.monotonic()`-keyed cache reachable at start** (tool freshness, `config_cache`,
   `oauth_token_cache`, RBAC): none may be pre-populated by warm-up. P2 deliberately warms
   clients and strategy ids, which are not time-bounded.
4. Dev A/B with `FirstTokenMs` (P1b) and the client-side send→first-delta gap, split cold
   vs warm; `get-agent-runtime` after `platform.yml` **and** after the next `backend.yml`.
5. Decide warm-up placement from the restore logs: if warm-up work lands in the snapshot,
   hold `/ping` until it completes so every restore inherits it.
6. **Prewarm on intent** (V2 spec §5a): a no-op `/invocations` action that takes no lease,
   writes no rows, charges no quota and makes no model call, fired from the SPA on composer
   focus with the staged session id. This is the only change that hides A3 + A4 + the first
   build from the user, and it is worth more than everything in P2–P4 on a cold turn. A
   later step pre-builds the agent for the current selection; keep it separate (selections
   change before send).

### P6 — Keep the room clean

- `count_tokens` stays local; the LTM retrieval stays bounded and one-attempt; the 100ms
  status poll stays. None of them are on this list because each was already measured and
  chosen.
- Every hook on `BeforeModelCallEvent` keeps capturing raw facts only (CLAUDE.md).
- A `BeforeToolCallEvent` hook does no IO for a call that can proceed as it is. It fires
  after the first token, but once per tool call, so its cost repeats on every tool round.
  `MCPSessionHealHook` probes the MCP client's session (~1–2µs on top of Strands' ~1.6µs
  dispatch of any callback pair) and reconnects only a session that already died, off the
  loop, on the call that would otherwise fail.
  `WebSearchDefaultsHook` (only while `WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED` is on) pays
  a string suffix test per call (~0.1µs), plus a dict copy on a `___WebSearch` call that
  names no `maxResults` (~0.3µs; both measured 2026-10-31, local). It replaces `event.tool_use` instead of writing into it, because that dict
  is the `toolUse` block already in history.
- Nothing in P2–P5 touches the prompt, `toolConfig` or restored history. If a change here
  ever needs to, it is a different spec.

### P7 — Prepare the turn at intent (2026-11-26)

**Status: built, behind `SESSION_PREWARM_PREPARE_ENABLED` / `features.sessionPrewarmPrepare` (in development, default off, app-api and SPA only; the Runtime has no flag, the request field is its trigger). On in the `development` GitHub environment and `environment.development.ts` since 2026-11-26, with `CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT=50`; off in prod. Not yet read on dev. Everything below about its effect is a Hypothesis.**

**Why now.** Before this change a prewarm returned right after auth and warmed only the microVM (**Read**, §5a). A prod read on 2026-11-26 shows what that leaves. Two samples, with their caveats: the percentiles are CloudWatch `AgentCoreStack/TurnLatency` over 14 days to 2026-11-26 (about 24k turns); the per-scenario splits are 731 turns on 2026-11-25..26, a holiday week.

| **Measured** (14 d) | p50 | p90 |
|---|---|---|
| Browser first answer text | 6.2 s | 15.8 s |
| Server first output | 4.8 s | 10.3 s |
| `ModelMs` | 3.7 s | 7.6 s |
| `PreludeTotalMs` | 0.63 s | 2.6 s |

| **Measured** (731 turns) | Share of turns | Prelude p50 / p90 | Rebuilt agent |
|---|---|---|---|
| Follow-up within 5 min | 60% | 0.38 s / 0.92 s | 2% |
| Idle 5 to 15 min | 13% | 0.61 s / 1.4 s | 3% |
| Idle 15 to 60 min | 8% | 2.0 s / 5.9 s | 89% |
| Idle over 60 min | 3% | 4.5 s / 5.9 s | 100% |
| First turn, or first seen in the window (nearly all prewarmed) | 16% | 1.9 s / 5.7 s | 99% |

The Runtime's idle timeout is 900 s, which is the step between the second and third rows. 77% of the 5 to 60 minute returns were also prompt-cache TTL misses, which a prepare does not address (see *Not in this change*).

Cold build stages, p50 / p90 ms: `tools.gateway` 400 / 660, `tools.extra` 300 / 1,400, `tools.mcp` 0 / 2,100, `prompt` 65 / 1,000, `finalize` 75 to 270 / 760 to 1,900. Cold builds hit 27% of turns. The prelude is a small part of a 6 s wait, but it is the part a prewarm can remove, and a first turn that was prewarmed still pays 1.9 s of it.

**What it does.** On the composer's first input the SPA sends `POST /chat/prewarm` with `prepare: true` and the selection the send would use, built by `TurnSelectionService`, the same builder the send calls. A new conversation keeps its page-load warm and adds the prepare at first input; an existing one sends the prepare instead of the plain warm. The SPA sends a plain warm instead when it cannot tell what the send would use (an unresolved Agent binding, a pending incognito toggle, tool or skill lists not loaded within the bound, an `@`-mention in the composer). app-api honours `prepare` only while the flag and session prewarm are both on, forwards only `_PREPARE_SELECTION_FIELDS` as `warm: true, prepare: true` with the user's token and `OAuth2CallbackUrl`, and admits it on its own ledger stage: a page-load warm never suppresses a prepare, a prepare counts as a warm, one prepare per conversation per rewarm window, and the per-user rate limit is shared. The Runtime (`_prepare_invocation`) runs the turn's own phases through `_run_invocation(prepare=True)` and builds through `_build_main_agent` into the agent cache.

**What it never does:** take the lease, write session rows, charge quota, search a knowledge base, call a model, write Agent use (`record_use` off), or validate and persist an Agent binding. **Read:** on a cache miss the build is a turn's build, so it still creates what that build creates: for a new session, the AgentCore Memory session and agent events (§2D `session_mgr`, `finalize`), and the MCP pre-flight as the user.

**Guards.** Every outcome is a 200 JSON body `{warmed, prepared, reason, cacheHit, ms}`.
- `preview`: a preview session persists nothing.
- `paused`: a paused turn's agent is the one its resume needs.
- `turn_active`: the lease is held, so a turn owns the conversation's agent.
- `quota`: over quota, nothing built.
- `refused`: a shared phase refused (model access, retired model, Agent not usable); the stream is discarded unrun.
- `uncacheable`: injected tools the cache key cannot describe, so nothing would be left of the build.
- `in_flight`: a prepare for this conversation is already building.
- `error`: anything else, logged.

**A send during a prepare.** `prepare.py` keeps an in-flight record keyed on `(user, session)`, never the session alone. `_build_main_agent` calls `wait_for_in_flight` before `get_agent`, so the send waits for that build, bounded at 30 s, instead of starting a second. It is a dictionary lookup: no I/O, so I11's inventory is unchanged (**Read**; the inventory test covers it).

**Why the key matches.** A prepare calls the turn's phases and `_build_main_agent`, never a copy, the same rule as the handoff brief. A prepare still misses when the selection changed after the first input, when an attachment's kind flips a tool gate, or when an `@`-mention routes the turn to another Agent. A miss costs what today costs plus one wasted build in a process that is already running.

**What to read on dev before turning it on in prod.**
1. The `turn_prepare` line and `PrepareMs` / `PrepareBuilt`: reasons, `cacheHit`, build ms.
2. `preparedAgeMs` on `turn_prelude`; `agent_build` on prepared against unprepared first turns, and on returns after 15 idle minutes.
3. `ClientPrepareTreatedFirstTokenMs` against `ClientPrepareHoldoutFirstTokenMs` (the browser's two arms; with the holdout at 0 every prepare is treated), and the probe's `TtftProbePreparedFirstTokenMs` against `TtftProbeWarmedFirstTokenMs` (§6E), which is the paired read that needs no user traffic.
4. app-api's `prewarm forwarded ... prepare=true prepared=... reason=...`.
5. R3: equal `toolConfigHash` and `systemPromptHash` between a prepared turn and its follow-up.
6. The share of prepares never followed by a send.

**Running the A/B.** With the flag on, set `CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT=50` and wait until each arm has at least `--min-n` (default 50) eligible turns. The arm is a hash of the conversation id, recorded as `prepareArm` on the server lines and the browser report, **on the first turn after the prepare or the holdout only** (`claim_for_turn` in the Runtime, `noteTurn` in the SPA; `preparedAgeMs` likewise). A prepare can only help that turn, so a follow-up carries no arm until the conversation is prepared or held out again, which happens on the first keystroke after the re-warm window. Then run `backend/scripts/prepare_ab_readout.py --prefix <prefix> --since 7d --holdout-percent 50` and read the caveats first: mixed builds, arm balance, an arm under its floor, mix shift. Logic: `apis/shared/costs/prepare_ab.py`.

- **The arms are intent to treat.** A treated conversation counts whether or not its prepare built anything, so a refused or cached prepare dilutes the effect and is not excluded.
- **What it cannot see.** A conversation whose microVM was gone before the send loses its arm on the server lines, equally in both arms; the browser report keeps it. Turns outside the experiment (`prepareArm` null, which is most turns: every follow-up no prepare preceded) and resumes are not compared. Records written before the arm was limited to the first turn (dev, 2026-11-26) carry it on every turn of the conversation; start `--since` after that deploy.
- **The verdict is a fixed rule**, printed with the readout: both server `totalMs` and client first token faster with intervals excluding 0 and no caveat fired is "effect confirmed". Anything under its floor prints `—`, never zero.

**Accept if (Hypothesis, the bar).** Prepared turns' `agent_build` p50 is at the cached-agent level (tens of ms) and their prelude p50 is near the warm follow-up's; `PreludeTotalMs` for unprepared turns does not move; no 409 is attributable to a prepare; R3 holds.

**Not in this change.**
- Warming the Bedrock prompt cache on idle returns: the 5 to 60 minute band is 77% TTL misses, but a zero-output Converse call is documented only for the first-party API and needs a dev test first.
- Re-preparing when the selection changes after the first input: it needs a rule for superseding an agent already built, and the first cut is measured without it.
- Preparing on page load for a new conversation: intent is weaker than a keystroke, and a prepare builds the agent, which a bare warm does not.

---

## 6. Regression plan — for hand-off

Written so a less expensive model can run it without this document's context. Three
parts: invariants that must never move, the checklist per plan item, and the dev recipes
that settle timing claims. Run everything from the worktree with the main checkout's
interpreter:

```bash
cd <worktree>/backend
PYTHONPATH=$PWD/src AWS_EC2_METADATA_DISABLED=true \
  <main checkout>/backend/.venv/bin/python -m pytest tests/ -q
```

`PYTHONPATH` is not optional: without it the interpreter imports `develop`'s code from the
main checkout and a green run proves nothing about the branch. Verify once with
`python -c "import apis.shared; print(apis.shared.__file__)"`. The suite's socket guard
fails any test that reaches the network; a new test that "passes" while hitting AWS is a
test whose assertion never ran.

### 6A. Invariants (assert before and after every change on this path)

| # | Invariant | How to check |
|---|---|---|
| I1 | **SSE frame order.** Head: `quota_warning?` → `quota_session_notice?` → `agent_notice?` → `citation*` → `message_start`. Deferred build: `agent_status{preparing}` first frame, `agent_status{prepared, durationMs}` before `message_start`, always paired. Tail: `message_stop` → interrupt events → `metadata` → `compaction?` → `done`. `session_title` may appear anywhere, at most once, never `"New Conversation"`. | `tests/routes/test_inference.py`, `tests/apis/inference_api/test_preparing_phase.py`, `TestRouteContract` (string pins in `routes.py`) |
| I2 | **Prompt-cache byte stability.** Same session, same configuration, consecutive turns: `toolConfigHash` and `systemPromptHash` identical; `historyHash` extends. Tool order in `toolConfig` is deterministic across builds. | `tests/agents/main_agent/test_prompt_cache_determinism.py`; on dev, `GET /admin/costs/sessions/{id}/calls` — consecutive rows with `cacheStatus=hit` and equal `toolConfigHash` |
| I3 | **One cache key per configuration, shared by all three callers.** The main turn, the resume (`is_resume=True`, `cache_write=False`, `memory_binding=snapshot.memory_binding`) and the MCP App dispatch (`cache_write=False`) compute the same key for the same session state. | `tests/apis/inference_api/test_get_agent_call_sites.py` (AST-pinned), `test_chat_service.py::test_resume_replay_from_snapshot_hits_same_cache_slot` |
| I4 | **Lease discipline.** Acquired exactly once per turn before the stream; released on every exit: stream end, cancellation, pre-stream `HTTPException`, pre-stream error; heartbeat cancelled first. | `tests/apis/inference_api/test_turn_lease_release.py`, `test_carried_steering.py` |
| I5 | **No session state on an agent instance.** `turn_lease`, `cancelled`, display-text arm, fingerprints, interrupt state are reset at the head of every turn; conversation list is aliased across instances **of the same `(session, user)`**, never across users on one session id; compaction state is re-read per turn. | `test_chat_service.py::test_second_cache_key_for_a_session_shares_the_conversation`, `::test_adoption_never_crosses_users_on_one_session_id`, `tests/agents/main_agent/session/test_compaction_deferred_apply.py`, `test_turn_based_session_manager.py` |
| I6 | **Early exits stream, they do not 4xx.** Quota exceeded, retired model without successor, model access denied (not granted, or disabled by an admin), blocked agent binding, archived project, an agent that is gone or that the caller may not use (one message for both, so the answer never says whether an id exists): a conversational `message_start … done` with the metadata event, persisted via `persist_synthetic_messages` — except the model-access denial, which is streamed only (it runs at B3, before the session row exists, and the turn never ran). A resume that can no longer be picked up (snapshot missing or past `paused_turn_ttl`, or ids the rebuilt agent never paused on) streams too, unpersisted, with `error_kind: "resume_unavailable"` so the SPA skips its post-resume reload. A resume entry with a null `response` streams `error_kind: "invalid_interrupt_response"` (unpersisted, retires nothing) at the head of the route, from the request alone, before the lease or any read. Only ownership (404) and duplicate turn (409) raise. | `tests/routes/test_inference.py`, `test_inference_unavailable_agent.py`, `test_model_retirement_routes.py`, `test_model_access_enforcement.py`, `test_project_harness_invocation.py` |
| I7 | **Attachment semantics.** CSV/XLSX never inline; PPTX never inline; oversized dropped with a note; per-message cap and byte budget applied before S3 reads; marker names follow attachment order; recovered attachments dropped when the turn carries its own. A model whose row declares TEXT input *only* never receives a document or image block, from this turn or from history (keyed on TEXT-only, never on a missing `DOCUMENT`: Claude rows declare `["TEXT", "IMAGE"]`). History is projected per call, never mutated, because the list is shared with a vision agent serving the same session. | `test_attachment_turn_guard.py` (19), `test_attachment_recovery.py`, `test_presentation_attachment_carveout.py`, `test_attachment_tool_autoenable.py`, `test_text_only_model_attachments.py`, `tests/shared/test_text_only_input.py`, `test_get_agent_call_sites.py` |
| I8 | **`turn_prelude` shape.** One line per agent turn with `stages`, `groups` (`preamble`, `agent_build`), `totalMs`, `isResume`, `deferredBuild`, `hasAssistant`; EMF metric names derived from stage names; disabled by `TURN_LATENCY_METRICS_ENABLED=false`. | `test_turn_timing.py` |
| I9 | **No network in tests.** | the socket guard in `tests/conftest.py` (fails at teardown) |
| I10 | **Warm-up never opens a connection** (until P2 deliberately adds the one strategy-id read). | `test_warmup.py` (`boto3.client` patched, assert no call methods invoked) |
| I11 | **No new round trip before the first token goes unseen.** Every AWS API call and HTTP request a turn makes before the model's first byte matches a committed inventory, per scenario and lane; and no `Before*` hook does awaited I/O before a later model call of a tool round. Counted, never timed. See §6F. | `tests/apis/inference_api/test_turn_path_io_inventory.py` against `turn_io/inventory.json`; regenerate with `UPDATE_TURN_IO_INVENTORY=1` |

Every row above pins behaviour; only I11 pins cost, and it is the one a change on this path
is most likely to move without noticing.

**Two detectors, one before merge and one after.** I11 is the pre-merge one: it fails CI
when a change adds a round trip before the first token, and it cannot see time. The
post-merge one reads time from the stage metrics (§6E, *Detecting a regression after
merge*): the release readout's per-build prelude table, which lists a stage whose p50
moved by more than max(30 ms, 5%), and the `turn-prelude-p50` alarm for a step nobody
ran a readout for. Between them, an added call fails a PR and slower work on the path
reaches a reader within a build.

A prewarm prepare (§5 P7) is covered by `tests/apis/inference_api/test_invocations_prepare.py` and must keep I4 (it takes no lease) and I11 (it adds no turn-path round trip).

### 6B. Per-change checklist

For each plan item, the cheaper model should: (0) run I11's inventory test, whose diff
says which round trips the change adds or removes before anyone reads a timing; (1) run the
named tests before touching anything and record the count; (2) make the change; (3) run the same tests plus the new
ones; (4) run the full suite once; (5) run the dev recipe and paste the numbers into the
PR with the *before* numbers from the same recipe on the same day.

| Item | Unit tests to add | Existing tests to run | Dev recipe | Accept if |
|---|---|---|---|---|
| P1a split `tools` | marks appear in order; `groups.agent_build` sums; per-server ms list is a property | `test_turn_timing.py`, `test_preparing_phase.py` | R1 on a first turn with one MCP tool enabled | sub-stages sum to `tools` ±5ms; a named owner of ≥60% of it |
| P1b first-token clock | `head_of_turn`, `pre_model`, `firstTokenMs` on the line; `FirstTokenMs` metric | `test_turn_timing.py`, `tests/agents/main_agent/streaming/` | R1 + R2 on a warm and a cold turn | `firstTokenMs` ≈ client send→first-delta minus the A2/A3 hop |
| P2 shared session at warm-up | see §5 P2 | `test_warmup.py`, `test_session_factory*.py`, `tests/agents/main_agent/core/` | R1 on three first turns per arm | `session_mgr` + `finalize` down by ≥ the parses removed (≥300ms cold); warm unchanged |
| P3a parallel constructor | see §5 P3a | `test_prompt_cache_determinism.py`, `test_base_agent_external_registration.py`, `tests/agents/main_agent/integrations/` | R1, R3 | `groups.agent_build` cold ≈ max not sum; I2 holds across 5 turns |
| P3b KB search ahead of build | see §5 P3b | `tests/routes/test_inference.py` (assistant cases), `test_project_harness_invocation.py` | R1 on a KB agent's first turn | `rag` mark ≈ 0 and `FirstTokenMs` down by ≈ the old `rag` |
| P4 bookkeeping off the path | see §5 P4 | `tests/routes/test_assistants.py`, `tests/routes/test_sessions.py`, `test_agent_binding_scoped_tools_e2e.py` | R1 + R4 | `head_of_turn` and `rag` down; every write still observed in DynamoDB after the turn |
| P5 V2 | per the V2 spec | `test_runtime_health.py`, infra `jest` | R2 cold vs warm, `get-agent-runtime` twice | no 424s on first turns; `FirstTokenMs` cold down |

### 6C. Dev recipes

**R1 — server-side stages.** Log group from SSM `/<prefix>/inference-api/runtime-id`
(the group is `/aws/bedrock-agentcore/runtimes/<runtime_id>-DEFAULT`; the prefix-named
group returns zero rows, not an error). Then:

```bash
aws logs filter-log-events --log-group-name <group> --filter-pattern turn_prelude \
  --profile dev-ai --start-time <epoch ms> --query 'events[].message' --output text
```

Lines are wrapped in OTEL JSON with escaped quotes. Confirm the image tag in
`/<prefix>/inference-api/image-tag` changed before trusting a number as "after". A window
that spans a deploy mixes two populations: read min or individual lines, never the mean.

**R2 — client-side first token.** In the in-app browser signed in to dev, wrap
`window.fetch` to `tee()` the `/chat/stream` body and timestamp frames matching
`agent_status|session_title|content_block_delta|done` from the moment of the request (the
recipe in the agent-state-feedback and session-title memories). The gap between request
and the first `content_block_delta` is the number the user feels; subtract `PreludeTotalMs`
(or `FirstTokenMs` after P1b) from the same turn to get the A2/A3 hop.

**R3 — cache stability.** `GET /admin/costs/sessions/{id}/calls` for the session; on
turns 2..n, `cacheStatus` should be `hit` with equal `toolConfigHash` / `systemPromptHash`.
`partial_miss` or a changed hash after a build change means tool order or prompt bytes
moved.

**R4 — the writes still land.** After an agent turn: the session's META row carries
`preferences.assistantId`; the assistant's `lastUsedAt` is today (first turn of the day);
the share row is marked interacted (non-owner). One `get-item` each.

**R5 — the A/B.** `backend/scripts/experiment_agent_build_arms.py` (from #1377) with
`AGENT_BUILD_EXPERIMENT=ab` set on the dev Runtime out of band. Pass env vars explicitly;
zsh does not word-split `$var`.

### 6D. The end-to-end matrix

Moved to [`docs/testing/smoke-regression.md`](../testing/smoke-regression.md), which
now owns the per-release matrix: §2.2 is the scripted half
(`backend/scripts/smoke_turns.py` runs the rows that need no human and asserts I1–I3 on
the wire), §3 is the in-app-browser half for the rows that need a rendered surface. Run it
once per release on dev, as before; the invariants above and the recipes in §6C are what
its failures point back at.

---

### 6E. Watching it over time

Three instruments, each blind where another sees. Read the user-facing one first.

| Instrument | Clock | Sees | Where |
|---|---|---|---|
| `Client*FirstTokenMs` (`features.clientTurnTiming` + `CLIENT_TURN_TIMING_ENABLED`) | The browser: send to first `content_block_delta` | Everything the user waits for: the SPA, the app-api hop, Runtime routing, the session start (a V2 restore) and the model | Top row of the turn-latency dashboard, and its 30-day daily trend |
| `ClientFirstVisibleMs` (same switches, same report) | The browser: send to the first output the user can read, which is the first `reasoning` frame that carries text, or the first `content_block_delta` when none came before it | The same path, stopped where the user starts reading. On a turn that thinks first it is earlier than `ClientFirstTokenMs` by the thinking the user watched | Second row of the dashboard, beside `ClientFirstTokenMs`, live and as a 30-day daily trend |
| `FirstTokenMs`, `PreludeTotalMs` and the stage metrics | Inference-api handler entry | The server's share, stage by stage | The rest of the dashboard |
| The scheduled probe (`TtftProbe*Ms`) | A Fargate task in the VPC, through the Runtime's public data plane | A stable baseline: one fixed turn an hour, independent of traffic mix and volume | Dashboard row 0b and the 30-day trend; the `ttft-probe-not-reporting` alarm |

How the client metric is recorded (`apis/app_api/telemetry/routes.py`, `TurnTimingService` in the SPA):
- One `POST /telemetry/turn-timing` per send, after the first token has arrived, fire-and-forget. A turn that ends before its first token, a resume and a "Continue" report nothing.
- Recorded as EMF under metric names, not dimensions, like every EMF caller here: `ClientFirstTokenMs` on every turn; `ClientFirstTurnFirstTokenMs` or `ClientFollowUpFirstTokenMs`; and, for first turns, `ClientFirstTurnWarmedFirstTokenMs` or `ClientFirstTurnColdFirstTokenMs`. A first turn starts its Runtime session and a follow-up usually finds it running, so one percentile over both moves whenever the mix does.
- Properties for Logs Insights on the app-api log group: `modelId` (the selected model, even when the request omits it as the default), `warmAgeMs` (time since this tab prewarmed the conversation, or null), `hasAgent`, `hasFiles`, `visible`, `spaVersion` (the bundle that measured it). Every EMF record, on every namespace, also carries the emitting service's `appVersion` and `build` (`docs/specs/release-ledger.md` D1), so a percentile can be read per version without a dimension. No message content, user id or session id.
- A turn is "first" when this tab knows the conversation as new and it has no messages, so an existing conversation sent to before its history loads stays a follow-up.

**The two browser clocks.** `ClientFirstTokenMs` stops on the first `content_block_delta` and
its meaning has not changed. The server's own `FirstTokenMs` stops on the first `reasoning`
event, so on a model that thinks before it answers the two disagree by the length of the
thinking: over 14 days of prod to 2026-11-26 the browser read p50 6.2 s against the server's
4.8 s, and on Opus 5.5 18.4 s against 7.1 s. The SPA shows that thinking as it streams (the
reasoning block opens itself while the model thinks, `ReasoningContentComponent`), so those
seconds are spent reading, and `ClientFirstVisibleMs` is the clock that says so.

- `firstVisibleMs` rides the same single report as `firstTokenMs`. The SPA notes when the first `reasoning` frame with non-blank `reasoningText` arrives (the event also carries empty and signature-only frames, which are nothing to read) and sends both numbers when the first delta lands. A turn with no thinking before its first delta sends the two equal, so the metric's percentiles are over all turns, not only the ones that think.
- app-api records it as `ClientFirstVisibleMs`, one metric name, and clamps it to `firstTokenMs`: the first token is itself readable, so a later value is a client bug. A report without the field (a tab still on a bundle from before it) records no `ClientFirstVisibleMs`, so during a deploy its sample count runs under `ClientFirstTokenMs`'s.
- Read the pair, not the new number alone: `ClientFirstTokenMs − ClientFirstVisibleMs` on one record is how long that user read thinking before the answer began. In Logs Insights on the app-api log group, `filter source = "spa" | stats pct(ClientFirstTokenMs - ClientFirstVisibleMs, 50) by modelId` splits it by model.
- It measures arrival, not attention: a thought short enough to fit the one line beside the "Thinking" headline is shown there, and a longer one in the box that opens under it. Either way the text is on screen when the frame arrives.
- Measured on dev on 2026-11-26, one turn each, in the browser, counted from the stream's response headers: Haiku 5.5 first thinking text at 3.0 s and first delta at 4.5 s; Sonnet 5.5 8.8 s and 24.2 s (183 text frames spread across the 15 s between); Opus 5.5 6.5 s and 25.7 s (209 frames). All three stream summarized thinking incrementally, not as one block when thinking ends.

How the probe runs (`apis/app_api/telemetry/ttft_probe.py`, `TtftProbeConstruct`):
- Hourly (`cron(17 * * * ? *)`), as a one-off Fargate task on app-api's own task definition family, with app-api's environment and role and the session retention pruner's schedule role (no new IAM resources; the stack is near CloudFormation's 500-resource limit).
- As one dedicated user, `CDK_TTFT_PROBE_USER_ID` (a Cognito sub). That user needs an **active headless grant**: sign in and enable headless runs, which lasts up to 30 days from that sign-in, so someone signs in with the probe account at least monthly. Its turns count against that user's quota (three short turns an hour). Unset, the schedule is DISABLED and no alarm exists.
- `CDK_TTFT_PROBE_MODEL_ID` pins the model. Pin one: unset means the user's default, which moves the baseline whenever the default changes.
- Each run: a cold first turn on a new conversation, a follow-up on it, then a second new conversation prewarmed and sent 5 s later. It records `TtftProbeColdFirstTokenMs`, `TtftProbeFollowUpFirstTokenMs`, `TtftProbeWarmedFirstTokenMs`, `TtftProbeWarmCallMs`, and `TtftProbeRuns` (or `TtftProbeFailures`), then soft-deletes both conversations. While `SESSION_PREWARM_PREPARE_ENABLED` (and `SESSION_PREWARM_ENABLED`) is on in app-api's environment, a fourth leg runs last: a third new conversation prepared (`warm` + `prepare` with exactly the selection its turn carries, built by one helper) and sent 5 s later, recording `TtftProbePreparedFirstTokenMs` and `TtftProbePrepareCallMs`; whether the prepare took (`prepared`, `prepareReason`, `cacheHit`) is a log property, and a prepare that did not take never fails the run. The prepared leg against the warmed leg is the paired, traffic-independent read of what a prepare buys on a first turn.
- One alarm, `ttft-probe-not-reporting`: no complete run for 3 hours, missing data breaching. A lapsed grant, an exhausted quota, a broken image and a stopped schedule all look the same from here; the task's `ttft probe` log line in the app-api log group says which.
- First manual run on dev (2026-10-10): cold 9,004 ms, prewarmed 2,321 ms, follow-up 1,533 ms, warm call 2,024 ms. One sample is not a baseline; set latency alarms on the probe's daily median after one to two weeks of it.

#### Detecting a regression after merge

§6F catches an added round trip before merge; nothing there sees time. Two readers of
`PreludeTotalMs` and its top-level stages do, after the fact. Neither adds anything to the
turn path: both read the EMF records `turn_timing.py` already writes.

| Detector | Reads | Fires on | Where |
|---|---|---|---|
| **Release readout, *Prelude* table** | Logs Insights over the Runtime log group, filtered to each side's `appVersion` (and `build`, for a build readout): every EMF record carries both stamps, so a deploy day splits cleanly | A stage whose p50 moved by more than **max(30 ms, 5% of the baseline p50)** with **≥ 200 turns a side**, listed under *Prelude moved*; `prelude_mix_shift` when the share of Agent turns or resumes moved | `apis/shared/costs/ledger_prelude.py`, `ledger_readout.compare_prelude`; `release_readout.py`, the Releases tab, the `/release-readout` skill |
| **`turn-prelude-p50` alarm** | `PreludeTotalMs` p50 over 6-hour periods, `IF(SampleCount >= 200, p50, 0)` | Over **1,500 ms** in 2 of the last 4 periods (one day) | `TurnLatencyObservabilityConstruct`; `CDK_OBSERVABILITY_TURN_PRELUDE_P50_MS` (`0` = no alarm) and `…_MIN_TURNS` |

**The noise band they were tuned against** (dev, 2026-11-11 → 11-22, and prod for the
alarm):

- On dev days with ≥ 200 turns, `PreludeTotalMs`'s daily p50 sat in **966–1,027 ms**
  (`PreambleMs` 343–368, `HeadOfTurnMs` 50–56), about ±3%, and a ~20 ms drop in
  `PreModelMs` and `AgentBuildMs` on 11-19 was plainly visible. A day with 11 turns read
  **7.4 s**: a quiet period's p50 is its cold starts, which is why both detectors carry a
  turn floor. The readout's 5% bar on a ~1 s prelude is 50 ms, outside that band; the
  30 ms floor keeps a 40 ms stage from "moving" on a few milliseconds.
- Per version on dev, 1.38.0 → 1.39.0 read 983 → 942 ms (n 873 / 556): −41 ms, inside
  the bar, not listed.
- 6-hour periods with ≥ 200 turns over 14 days: dev **955–1,088 ms**, prod
  **510–1,366 ms**. Prod swings with traffic mix: per version, 1.37.0 → 1.38.0 read
  564 → 769 ms p50, with `RagMs` 215 → 50 ms because Agent turns fell from most turns
  to about a quarter, while `PreambleMs` (101 → 281) and `PreModelMs` (90 → 240) rose on
  every turn. The alarm's 1,500 ms clears prod's worst healthy period by about 10%, so
  it is a gross-regression detector (about half a second on dev); the readout is the
  fine one.

**Why a fixed threshold, not anomaly detection.** A harness regression is a level shift
that persists. An anomaly model treats a persistent level as the new normal within days
and stops alarming, and a band trained on prod's mix swings and on low-volume cold-start
periods would be wider than the step it is meant to catch. A fixed threshold reads the same
in a PR as on the console, and the readout covers the small steps per build.

**What they cannot see.** Everything before handler entry (§2A: the SPA, app-api,
Runtime routing, session start), which only the client metric and the probe measure; and
the model's own first byte, which `PreludeTotalMs` excludes by design.

Reading drift: compare the daily medians on the dashboard's trend widget, first turns and follow-ups separately, and when one moves, slice it by `modelId` in Logs Insights before calling it a regression; a change of default model moves every percentile. The probe's latency alarms still wait for its baseline (see the probe); the prelude has one (above).

#### Recorded comparisons

A dependency bump or a change on this path that gets measured by hand lands here,
with the statistics it actually supports. `smoke_turns.py` is the usual
instrument, and its first-token line is the number quoted.

**strands-agents 1.57.2 → 1.61.1, bedrock-agentcore 1.24.0 → 1.24.2** (PRs
`71c24232` + `961b8f7a`, measured on dev 2026-10-20). Both runs
`scripts/smoke_turns.py --auth headless-grant` against dev, same rows, same user,
same day; pre-bump on the image deployed 20:06:18Z (which carried #1681 and
#1686 but not the bump), post-bump on `78321529`.

| first token | pre-bump | post-bump | Δ |
|---|---|---|---|
| min | 1,365 ms | 1,355 ms | −10 ms |
| median | 4,062 ms | 4,242 ms | **+180 ms (+4.4%)** |
| max | 4,611 ms | 4,849 ms | +238 ms |

**Read this as "no evidence the bump moved TTFT", not as "TTFT unchanged."**
Six turns per side, and every smoke row opens a new session, so each measurement
is a cold agent build — the noisiest thing on this path. That sample has no power
to detect anything under roughly **500 ms**, so the +180 ms median sits inside
expected variance and a real regression smaller than half a second would have
passed this comparison unnoticed. The budget in §1 is not satisfied by this
number; it is merely not contradicted by it. Anything claiming a TTFT effect at
finer resolution needs the probe's daily medians (above) or a purpose-built A/B,
not a six-turn smoke run.

### 6F. The call inventory (I11)

Every other signal on this path is post-merge: the eval harness's `firstTokenMs` moves
20–115% a night per family on its own, the smoke pass prints a client median, the TTFT
probe is not enabled everywhere, and the stage metrics are read per build by the release
readout and alarmed only on a gross step (§6E, *Detecting a regression after merge*). So a
harness regression is found after it ships to dev, if someone looks. The inventory turns the
TTFT rule in CLAUDE.md into a CI failure without a clock: it counts round trips.

**What runs.** `tests/apis/inference_api/turn_io/driver.py` drives four turns through the
real `invocations` handler in a fresh process (a first turn on a new microVM meets every
per-process cache empty; inside a pytest worker its inventory would depend on which tests
ran first): every route phase in §2B, the real agent build (§2D, Strands included), and the
head of the stream (§2C) up to the model call. The deployment is seeded through real code
(`turn_io/world.py`): the bootstrap seeder's catalog (24 default tools, all granted, the
default models, the quota tier, the bundled skills), a user with full-length personal
instructions, an Agent with a knowledge base and tool bindings, a Shared Project, and a PDF.

| Scenario | The turn |
|---|---|
| `first_turn` | New conversation, cold process: every default tool, a skill, a PDF |
| `warm_follow_up` | Same conversation and configuration: an agent-cache hit. Its model calls a tool first |
| `tool_round` | The window between `warm_follow_up`'s first and second model calls |
| `agent_mention` | Same conversation, `@`-mentioning the knowledge-base Agent |
| `project_turn` | New conversation on the project's harness |

**How it records.** `turn_io/recorder.py` registers a botocore `before-call` handler on
every client at its first call (clients on any `boto3.Session`, so the Memory SDK's and
Strands' fresh sessions included) and answers from an in-memory fake, so nothing reaches a
socket and `after-call` still deserializes; `httpx` transports are patched to record and
refuse. Each call carries its innermost `src/` frame as its origin and, when it ran inside
a Strands hook callback, the event and callback.

**Lanes.** Every task spawned during the turn, and every piece of work handed to a thread
pool, is a link in a *lineage* held in a context variable. A call is **awaited** when it ran
on the model call's own lineage before the next link was spawned, or in pool work its
submitter blocked on with nothing in between (`asyncio.to_thread`, an awaited
`run_in_executor`, `submit(...).result()`). Anything else is **concurrent**: a task or
thread beside the path, which costs first-token time only if it outlasts what it overlaps.
Both are decided from program order, not timing, so five parallel runs produce the same
file. Four small tests in the same module pin the split on toy code.

**What fails.** Any difference from `turn_io/inventory.json`, with a message naming the
scenario, lane, call and origin, and pointing here; and any awaited call inside a `Before*`
hook before a later model call of a tool round (those hooks repeat on every round). Adding
one `get_item` to `_prepare_session_state` fails all four turn scenarios as
`awaited +1: dynamodb.GetItem sessions-metadata <- …routes.py:_prepare_session_state`. A
deliberate change regenerates the file, and the diff is what review reads:

```bash
cd backend && UPDATE_TURN_IO_INVENTORY=1 uv run python -m pytest tests/apis/inference_api/test_turn_path_io_inventory.py
```

**What it cannot see.** Time: it counts round trips, so a call that got slower, or a
concurrent one that started outlasting its overlap, is invisible (that is §6E's job). Code
the fixture does not reach: MCP servers (no network, so none are configured; the §2D
pre-flight is not covered), resume, continuation, handoffs, workflow runs, folders,
spreadsheets and decks. Branches the fake answers differently from AWS: it applies key
conditions and `SET`/`ADD`/`REMOVE` updates but ignores filter and most condition
expressions, so a path that depends on one is recorded as this fixture takes it. A fake
failure is reported as a problem, never swallowed, because the code under test often
catches the exception and quietly takes another branch.

**First readout** (develop @ `72115810`, 2026-11-22), awaited / concurrent calls before the
first byte: `first_turn` 31 / 12, `warm_follow_up` 9 / 3, `agent_mention` 14 / 8,
`project_turn` 23 / 14, `tool_round` 3 / 3, and no `Before*` hook I/O on the second model
call. What the file shows, read off it rather than measured:

- A cold first turn reads the tool catalog row by row: 24 awaited `GetItem`s from
  `ToolCatalogRepository.get_tool` (the registry stage, §2D) beside 24 concurrent ones from
  `get_tool_updated_at` (the freshness hash). A warm follow-up reads none.
- A warm follow-up still makes three `SessionLookupIndex` queries before the model:
  `load_session_meta` (B1), `_get_session_metadata_cloud` and the session manager's
  `_get_session_via_gsi` (compaction state, re-read per turn by I5).
- An Agent turn writes before the model on every turn: `bump_last_used_at` and, on a
  project harness, `_store_session_metadata_cloud` and `_backfill_session_aggregates`
  (B8's bookkeeping; §5 P4).

## 7. Clarity refactors

The route's phases are now named functions with typed results, in the order the map
lists them, so the handler reads as the sequence §2B describes. Behaviour-preserving by
construction: each extraction moves a contiguous block, keeps every module-level seam the
tests patch (`_load_user_settings`, `_resolve_fallback_model`, `get_agent`,
`ensure_session_metadata_exists`, …) and every string the `TestRouteContract` and
call-site AST tests pin. See the PR that introduced this document for the list.

Next, in this order, each its own PR:

1. The assistant block (B8) into `resolve_agent_turn(...)` returning either a refusal to
   stream or the resolved instructions/overrides/citations, with its writes moved per P4.
   *Done as `resolve_turn_agent` (2026-11-03)*, with the same order and the same awaits:
   access, version snapshot, the use writes (skippable with `record_use=False`), the
   project gate and its two tasks, `resolve_agent_invocation` and the full-context load.
   Binding validation stays ahead of it, and the KB search, `compose_turn_system_prompt`
   (steps 5–5a), the project-memory await and binding persistence follow it. The custom
   prompt and plain-turn personal instructions are `apply_turn_prompt_extras`. Split out
   so a handoff brief resolves the agent a turn would (agent-handoffs-and-consults.md
   §4.5.1). The P4 write moves are still open.
2. The build's three sync→async bridges (F8) into one `run_blocking_async(coro)` helper
   with the contextvar capture in one place.
3. `stream_with_quota_warning` and `_guarded_stream` into a `TurnStream` object that owns
   the head frames, the build, the lease heartbeat and the title poll, so the handler ends
   at "return the stream".

Rules that keep this legible afterwards: a phase function takes what it reads and returns
what it produces (no closure over handler locals); a phase that can end the turn returns
the `StreamingResponse` or raises, it does not set a flag; every new stage gets a mark; and
a comment that explains *why* stays with the code it explains, not in this document.

---

## 8. Open questions

- What is inside `agent_build.tools` (P1a answers it).
- ~~What C3 costs on a long conversation~~ — measured 2026-10-02 (§5 P4): ~2.25ms per
  event plus a page step, ~390ms at 100+ events; off the critical path since #1403. The
  global read was kept (voice and `@`-mention writers), so the voice+text question no
  longer blocks anything.
- The container's ratio for service-model parsing (laptop ~150ms each).
- Whether AgentCore Runtime tolerates `/ping` being blocked for the length of a cold build
  on V2 as it evidently does on V1.
- Whether a `CfnMemory` custom resource is worth it to make strategy ids environment
  configuration instead of a start-up read.
