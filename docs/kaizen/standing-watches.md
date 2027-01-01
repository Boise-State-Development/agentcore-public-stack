# Kaizen standing watches

State for the `kaizen-research` skill's standing watches: what is tracked, what upstream has landed, and what was settled by measurement. The skill reads this file every run and updates it in the research PR.

2a. **Prompt caching across providers — standing watch (added 2026-09-05)**

   We carry custom code that exists only because Strands' caching support is
   Bedrock/Anthropic-shaped. Upstream is converging on a provider-agnostic
   `CacheConfig`, so this is *mostly* a **subtraction** item: each upstream landing
   should delete code here, not add it. Check every run, and check it for *all*
   cacheable families — Anthropic, OpenAI/GPT, and any newly cacheable model — not
   just the one that prompted this.

   ⚠️ **Amended 2026-09-11: it is not subtraction-only, and the second half is now
   the more valuable one.** Two kinds of drift matter, and only the first deletes
   code. **(i) Convergence** — upstream absorbs something we hand-roll; propose the
   swap. **(ii) Coverage** — a Bedrock family gains prompt caching that *neither*
   we nor upstream will use, because both gate on the same `_cache_strategy`
   string test for `"claude"`/`"anthropic"`. Measured that day: **Nova Micro
   accepts an explicit system cachePoint and honors it** (7,203 input tokens → 2,
   7,201 cache-written) while `bedrock_cache_points_supported()` refuses it. That
   is caching left on the floor, it grows every time AWS ships a cacheable model,
   and no test can catch it — a string predicate keeps answering the same thing
   while the platform moves underneath it. Coverage findings are **additions**;
   file them anyway.

   Our carried code, and what would retire it:

   | Ours | Retired by |
   |---|---|
   | ~~`usage_normalization.py` — maps `cache_write_tokens`, which Strands drops~~ | **Retired** in #1683 (2026-10-20). [harness-sdk#4193](https://github.com/strands-agents/harness-sdk/pull/4193) (ours) shipped in `python/v1.57.2`. `TestStrandsSdkContract` pins the upstream mapping, so a regression fails there |
   | `usage_normalization.py` — disjointness shim for OpenAI's inclusive `input_tokens` | **Not retired by upstream — see the #4618 warning below.** [#3546](https://github.com/strands-agents/harness-sdk/issues/3546) closes once [#4617](https://github.com/strands-agents/harness-sdk/pull/4617) merges; its successor [#4618](https://github.com/strands-agents/harness-sdk/issues/4618) picks the *other* convention |
   | `build_prompt_cache_key()` in `bedrock_responses.py` | `strands/models/_openai_cache.py::apply_cache_config` — **already on upstream main**, maps `CacheConfig.cache_key` → `prompt_cache_key`. **Keep ours; do not adopt this as a swap.** Ours is derived from the system-prompt and tool-spec fingerprints, so same-prefix requests from *different* conversations route to one cache. Upstream's default key is `strands-<session_id>` (#4083), so a swap makes every new GPT conversation's first call write the static prefix instead of reading it (`scoping/strands-1-55-to-1-63-adoption-audit.md` ▸ #3; the 1.65.0 readout's row 7 agrees). Passing our own key as `cache_key` would keep the routing, but that only moves the same line, and it buys the next hazard: ⚠️ **(checked on the 1.65.0 bump)** since 1.64.0 (#5418) any `cache_config` on `OpenAIResponsesModel` also places `prompt_cache_breakpoint` checkpoints through the history on GPT-5.6, the end-of-history placement measured at +11.8%. So any future `cache_config` on that path needs `messages_ttl=False` and a green `TestNoUpstreamMessageCheckpoints`. |
   | `apply_explicit_prompt_cache()` (breakpoints) | No upstream equivalent yet — `apply_cache_config` emits no `prompt_cache_breakpoint`. Ours is OFF by default (measured 57% worse); don't re-enable without re-running the probe. |
   | `cache_ttl_seconds_for()` in `observability/prompt_cache.py` | A model-derived TTL upstream. Note `apply_cache_config` maps ttl to `prompt_cache_retention` (`in_memory`/`24h`), *not* GPT-5.6's `prompt_cache_options.ttl: "30m"` — so these are not yet the same concept. |
   | `bedrock_cache_points_supported()` + the hand-placed system cachePoint | **NOTHING upstream can retire this — settled by measurement 2026-09-11, do not re-propose.** `format_request` copies `system_prompt_content` verbatim and `_apply_system_cache_ttl` never removes a point, so the block reaches Bedrock, which answers `AccessDeniedException` on a model that can't cache. The rejection is Bedrock's, not the SDK's. Only its `tools_ttl` half is redundant (upstream applies the same test at `bedrock.py:579`). ⚠️ **(2026-11-20; released in python/v1.66.0, 2026-11-27 check)** upstream (#6149/#6292) now places Nova *message* cache points under `strategy="auto"`, with no tools point and no TTL. Since `model_config.py:689` passes `auto` for every Bedrock model and `cache_points.py:19` still refuses Nova its system point, a cataloged Nova model would get message points with no system point ahead of them. On the 1.66 bump, probe Nova and decide whether to widen `cache_points.py` (system point only). |
   | `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` in `bedrock_responses.py` (GPT-6.2/6.3 system prompt as a `developer` message) | ⚠️ **Kept (2026-12-20, #2903): upstream's mover never runs on our model class; see Status 2026-12-25.** Earlier plan: **Retire on the first pinned release carrying [harness-sdk#7054](https://github.com/strands-agents/harness-sdk/pull/7054)** (merged 2026-12-11, unreleased as of 1.69.0): it gives `gpt-6.3-astra` `systemPromptPlacement: "message"`, which 6.2 already has (#6396, 1.66.0), so on 1.69 the shim is a no-op for 6.2 and live only for 6.3. Measured 2026-12-13: Astra 6.3 caches 0 of 7,248 `instructions` tokens, 7,246 as a developer message. Also watch [#7066](https://github.com/strands-agents/harness-sdk/pull/7066) (open): a `gpt-6*` family pattern would cover the next GPT-6.x before anyone writes its entry, and would move GPT-6 and 6.1 Sol too, which `test_every_other_model_keeps_instructions` flags on the bump |

   ⚠️ **harness-sdk#4618 (tracked from 2026-09-25) inverts our convention. It is a
   pin-bump hazard, not a subtraction.** #4618 proposes one canonical `Usage`
   convention, semconv **subset**: `inputTokens` *includes* cache reads and
   writes, and `totalTokens == inputTokens + outputTokens`. It enforces this at
   the provider boundary, so the **Bedrock and Anthropic adapters would fold
   cache tokens into `inputTokens`**. Everything we own assumes the opposite,
   the disjoint Converse convention: `CostCalculator.calculate_message_cost`,
   the context-size sum in `stream_coordinator.py`, `observability/prompt_cache.py`
   and `prefix_tokens.py`, and the `C#` metadata rows. The day a pin containing
   it lands, every cached Bedrock token is billed twice (input rate *plus* the
   cache rate), and a cache write is billed at the input rate plus the 1.25×
   premium. On our default path that is most of the prompt. Nothing errors,
   and the only symptom is cost and quota inflating on cache hits.
   `normalize_usage()` would have to learn to subtract for Bedrock too. Its
   docstring's "leaves Bedrock usage untouched" would then be the bug. Direct
   boto3 Converse callers (e.g. `app_api/chat/converse_routes.py`) keep the
   disjoint shape, so two conventions would coexist inside our own code. The
   proposal also adds a reasoning-token field (a *subset* of `outputTokens`,
   so it is a breakdown, never an extra charge). Status at filing: open,
   "warrants a short design doc before implementation", no PR yet.

   Each run, answer:
   - **#4618:** did a design doc, a PR, or a release note land? Does any adapter
     in the pinned version (or the candidate bump) now fold cache tokens into
     `inputTokens`? Check Bedrock specifically:
     `strands/models/bedrock.py` usage handling, and whether `_total_prompt_tokens`
     still exists (its deletion is the tell that the flip shipped). If it
     shipped, **the bump PR must carry the matching `normalize_usage` change**,
     plus a live check that one cached Bedrock call prices identically before
     and after. Queue it as a blocking gate on the bump, not an idea.
   - Does the pinned Strands version now ship `_openai_cache.py` / a `CacheConfig`
     that covers a provider we hand-roll? If so, propose the swap and say which of
     our modules shrinks.
   - Did `CacheConfig` gain a field (`cache_key`, `tools_ttl`, `system_prompt_ttl`, …)
     that maps onto something we do manually?
   - Any new Bedrock model family with prompt caching? Confirm which API surface
     serves it — GPT-5.6 caches **only** over the Responses API, and the same model
     over Converse caches not at all. Then **measure it, don't read it**:

         cd backend
         AWS_PROFILE=dev-ai uv run python scripts/probe_bedrock_cache_point_support.py \
             --model-id <the new model id>

     One command, ~$0.01, and it answers both layers at once — what the pinned
     Strands emits for that id, and whether Bedrock accepts and honors an explicit
     cachePoint. A row where Bedrock caches but `_cache_strategy` is `None` is a
     coverage finding (ii) — file it. Use `--offline-only` for a free check of the
     SDK half alone after a pin bump.
   - Movement on #3546 / #4617 / #4618, and whether #4193 has reached a release.
     All of them change what our cost math may assume.
   - **Status 2027-01-01:** python/v1.72.0 (12-31) changes nothing under `strands/models/`, so no new cache gate, and
     `model_info.json` is byte-identical. #4618 still open (last updated 11-18); `_total_prompt_tokens` is still at
     `telemetry/metrics.py:185`, so it is not a bump gate. 1.71.0's #7146 hazard is closed by `pin_mcp_tool_lists` (#2938).
     Opus 5.6 and Sonnet 5.6 cache reads are 0.05x input (public price file), not the 0.1x `CLAUDE.md` gives as the
     general rule. Kimi K3.2 Flash (12-30) lists explicit prompt caching: probe it before curating.
   - **Status 2026-12-25:** the `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` shim **stays**; the 1.70.0 bump (#2903) found that
     `BedrockRuntimeResponsesModel._format_request_system_prompt` always returns `instructions`, so upstream's mover never
     runs on our model class, and its message shape would re-write live GPT-6.2/6.3 prefixes. python/v1.71.0 (12-23) has no
     `Usage` change in the wheel diff, so #4618 is still not a bump gate (the issue itself wasn't re-checked). New cache
     hazard on that bump: #7146 changes `toolConfig` mid-conversation when an MCP server announces a tool-list change; gate
     it (`scoping/strands-1-71-0-readout.md`). Claude 5.6 refuses a history whose prefix changed ahead of a thinking block
     unless `drop_block` is sent, which we do (#2909).
   - **Status 2026-12-18:** python/v1.70.0 (12-15) ships **#7054**, so the `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` row
     above now meets its retire condition (6.3 Astra has `systemPromptPlacement: "message"`; #7066's `gpt-6*` pattern is
     still open, so GPT-6 / 6.1 are unchanged). #7171 caches tools by default under `CacheConfig`, inert for us because
     `model_config.py:757` always passes `tools_ttl`; #6917 drops cache points over four, inert (we place at most three
     kinds). Golden-request + cache-point + tool-order tests: 40/40 on both wheels. #4618: no `Usage` change in 1.70.0;
     not re-checked beyond the wheel diff. See `scoping/strands-1-70-0-readout.md`.
   - **Status 2026-12-11:** no Python release since 1.69.0, so no new bump gate; #4618 not re-checked beyond that.
     GLM 5.4 (GA 12-04) publishes a cache write labelled **30m** ($1.75 Global / $1.925 US per MTok), which matches
     neither our 5m nor 1h TTL in `cache_ttl_seconds_for()`: probe it before curating. Claude Code 2.1.339 fixed a side
     call that used the subagent TTL instead of the main prompt's and re-wrote the whole conversation, the same class
     as our side calls next to `watch_static_prefix_ttl`.
   - **Status 2026-12-04:** #4618 unchanged; no `Usage` change in python/v1.68.0 or v1.69.0, so still no bump
     gate. New in 1.68.0: #6548/#6607 place cache points for GPT-5.6+ **on Converse**, falling back to implicit
     caching (and remembering the refusal per region) when Converse refuses them. Inert for us, since every curated
     GPT row is `apiMode: 'responses'`, but a hand-added GPT-5.6 Converse row would get upstream's points unmeasured:
     probe it first. Also #6604: stateless Responses calls now replay encrypted reasoning
     (`include: ["reasoning.encrypted_content"]`), a request-shape and per-turn input change on every GPT call; a
     gate on the bump (`scoping/strands-1-69-0-readout.md`). Claude Code 2.1.334 prices `cacheWrite5m` /
     `cacheWrite1h` separately and adds the Haiku 5.5 long-prompt card, matching our model.
   - **Status 2026-11-27:** #4618 unchanged. `_total_prompt_tokens` is still at `telemetry/metrics.py:184` in
     the python/v1.67.0 wheel, so there is no bump gate. #6399 (1.67.0) adds `usage_by_model` and a
     genai-prices cost plugin. It doesn't change the `Usage` convention and isn't a swap for `CostCalculator`.
     #6082/#6149 (Nova `auto` cache points) **shipped in 1.66.0**. A cataloged Nova chat model now gets up to
     three message points and Strands' own system point, so the 09-11 coverage gap closes upstream for Nova.
     No curated row is a Nova chat model, so the probe is owed only when one is added. #6396 (GPT-6.2 system
     prompt cached as a `developer` message) also shipped in 1.66.0; it applies only to GPT-6.2, which we don't
     curate yet. See `scoping/strands-1-67-0-readout.md`.
   - **Status 2026-11-20:** #4618 still open (updated 11-18), no PR; the cost-estimation design
     (#6298/#6399) explicitly defers to it. `_total_prompt_tokens` still at `telemetry/metrics.py:184`
     on main, so no bump gate. #3546/#4617 closed 09-28. GPT-6.2 (Sol/Astra, GA 11-17) caches its
     system prompt over Responses only as a `developer` message, never as `instructions` (#6396;
     opencode measured ~14k → 3 uncached tokens a step). Probe it before curating.

   ⚠️ Never adopt an upstream caching default on inspection alone. This stack has
   already shipped one caching change whose premise was wrong and cost ~57% more
   in a live measurement. `backend/scripts/probe_gpt56_cache_rates.py` is the gate:
   beat the current arm, measured, before switching.

   ⚠️ **A caching A/B measures nothing if its prefix is under the model's minimum.**
   Below that floor Bedrock **silently ignores** the cache point — no error, no
   cache buckets, a result indistinguishable from "unsupported". Measured on Haiku
   4.5 in us-west-2 (2026-09-11): 2,351 and 3,911 tokens wrote **nothing**, 5,202
   wrote in full — a real floor of **4,096**, twice the 2,048 the first-party
   Anthropic docs publish for Haiku. Do not trust a vendor-documented minimum;
   bracket it. This already produced one false "does not cache" against our own
   production model.

2b. **Multi-agent patterns and inter-agent communication — standing watch (added 2026-10-13)**

   This is strategic: composing agents (agents as tools, Swarm, Graph, messages
   between conversations, and eventually a drag-and-drop canvas in the Agent
   Designer) is where the platform is headed. Three living specs carry the plan,
   and this watch keeps them true:

   - `docs/specs/multi-agent-patterns.md`: the pattern map, the shared sub-agent
     runner (§4), what Strands handles vs. what's ours (§4.2), the Designer
     composition model (§6), the sequence (§8)
   - `docs/specs/agent-handoffs-and-consults.md`: handoffs (Phase 0), deliveries
     (§4.8), consults (Phase 1), messages between conversations (Phase 2)
   - Also read the header and Status of `docs/specs/chief-of-staff-thread.md` §9 (task
     cards are the only headless handoffs) and `docs/specs/personal-assistants.md`
     (a personal assistant's copy degrades like a project harness), added 2026-12-11
   - `docs/specs/workflow-runs.md` (added 2026-11-20): several Agents handed work
     under one approval, returned as one delivery with parts (step 1 built behind
     `WORKFLOW_RUNS_ENABLED`, off; step 2's saved workflows, prompt and checklist
     steps, version pinning and sharing live in `docs/specs/workflow-designer.md`)

   Read all three before scanning. Lens (b), **capability unlock**, usually dominates
   here, but subtraction matters too: each upstream release that ships a piece of
   §4's substrate (nested interrupts, multi-agent session persistence, per-node
   metering, nested streaming) is a piece we shouldn't build.

   Sources:
   - **Strands multi-agent.** In each harness-sdk release, look for changes to
     `strands-py/src/strands/multiagent/` (`swarm.py`, `graph.py`, `a2a/`, `_snapshot.py`,
     `_agent_tool_streamer.py`) and to the vended tools in `strands.vended_tools`
     (`subagent`, `graph`, `swarm`, `programmatic_tool_caller`). (`strands-agents-tools`
     is deprecated; its multi-agent tools moved there.) Shares source 2's web requests; no extra budget.
   - **A2A protocol.** The spec and SDK releases (confirm the current repo; it moved
     to the `a2aproject` org), and AgentCore Runtime A2A support in source 1.
   - **Inter-agent patterns in shipped harnesses.** Claude Code's changelog (source
     6) for subagents, cross-session messaging and agent teams; opencode (6a) for
     sub-agent and task delegation.
   - **Visual agent composition.** Products that let users wire agents together
     (e.g. Amazon Bedrock Flows, OpenAI's agent builder, LangGraph Studio). Pattern-only
     references for the Designer canvas (§6 of the patterns doc); 1–2 requests, and
     only when a release headlines composition.

   Each run, answer:
   - **Did §4.2 move?** Does the pinned Strands version (or the candidate bump)
     change how Swarm/Graph handle interrupts, `session_manager`, hooks, plugins or
     prebuilt nodes? Does either of §4.2's two verify-firsts now have an upstream
     answer?
   - **Did anything retire a piece of the substrate?** Name the row of the patterns
     doc §4 table it retires, and what we'd no longer build.
   - **Did our own code move?** `git log origin/develop --since="7 days ago"` plus a grep for
     the names the specs promise: `HANDOFF#`, `DELIVERY#`, `apis.shared.handoff`,
     `resolve_turn_agent`, `send_to_conversation`, `consult-`, `strands.multiagent`,
     `Binding.kind` `'agent'`, `WFRUN#`, `workflow_runs_enabled`, `suggest_handoff`, `run_agent_headless`, `handoff_context`, `runClaimedAt`, `task_run`, `is_personal_assistant` / `degrade=`, `is_read_only`. A landed PR means a spec's **Status** line, phase
     table or "what already exists" section is now stale.
   - **Does any claim in either spec no longer hold?** A pinned version, a parameter
     name, a "not used in `backend/src`", a cost figure, a gate assumption.

   **Output: a "Spec sync" list** in the research doc (see the template). Each entry
   names the doc and section, quotes the stale claim, cites the evidence (URL, commit
   or file:line) and gives the proposed replacement text. Queue each as a review-queue
   item with **Surface: docs**. This skill still never edits the specs; the sync lands
   in its own small PR after review, like every other idea. An empty week says
   "no drift found" explicitly, so silence is distinguishable from not checking.

   **Upstream signals to track (2027-01-01):** our pin moved to 1.71.0 (`5be93f781`, #2938). python/v1.72.0 (12-31) is the
   candidate: its only `strands/multiagent/` change is #7630, a fresh Swarm run clears `shared_context` (a reused
   instance leaked it before). Open Graph resume bugs #7563, #7570 and #7611 (fix PRs #7572, #7578): don't build on Graph
   resume yet. Neither §4.2 verify-first has an answer and no §4 row retires. Draft #7573 (TypeScript agent teams) has the
   shape of handoffs Phase 2. A2A unchanged (v1.0.1). Our code: setup starts a personal assistant's thread with a hello
   (`85ef4af04`), and the thread takes the assistant's name (`44eff164d`). 12 new Spec sync rows (one corrects two queued
   rows); 0 of the 28 older open rows applied.

   **Upstream signals to track (2026-12-25):** our pin moved to 1.70.0 (`9d71e6e37`, #2903), so last week's #5476, #6922,
   #4423, #4307, #6417 and #6820 are now in the pinned version. python/v1.71.0 (12-23) is the new candidate and changes
   `strands/multiagent/` again: #7287 `GraphBuilder.set_max_concurrency`, #7198 a paused Graph/Swarm starts a new task
   clean, and #5347 an early `aclose()` closes child agents. Neither §4.2 verify-first has an answer and no §4 row
   retires. #6404 (deferred-tool search) is TypeScript-only. a2a-python v1.5.0-rc.0 implements A2A 1.1; the spec's latest
   release is still v1.0.1, so watch for 1.1 final. Our code: standing-thread handoff rows became a user task list (#2927:
   `/tasks`, `TASKREF#`, `origin.source: "user"`, `fileUploadIds` on Run), so add `TASKREF#` to the grep list; tool search
   for personal assistants is designed, not built (#2925). 5 Spec sync rows (one corrects four 12-18 rows to 1.70.0);
   0 of the 8 from 12-18 applied; 26 earlier rows open.

   **Upstream signals to track (2026-12-18):** python/v1.70.0 (12-15) is the first release since #6093/#6281 to change
   `strands/multiagent/`: #5476 request-wide `limits=` on Graph/Swarm (the [2026-11-03] row wrongly credited 1.63.0),
   #6922 Graph order follows `add_node`, #4423 a cancelled child raises instead of a false `COMPLETED`, #4307 agent tools
   receive the parent's `invocation_state`, #6417 vends `programmatic_tool_caller` (nested approvals still refused).
   Around them: #6820 deep-copies interrupt state in snapshots, #4266 makes `BeforeModelCallEvent` interruptible, and
   #4797/#6847 deprecate repository session managers and conversation managers (removal in v2.0.0). Our pin is 1.69.0,
   so §4.2 hasn't moved for us; neither verify-first has an answer; no §4 row retires. Our code: #2822 adds the first
   `HandoffTurn` refusals for workflow steps; `sort_tools` (`0da1a75b2`). 8 new Spec sync rows; the 9 from 12-11 applied
   (#2888); [2026-12-04] chief §9.4 already applied; 40 earlier rows open. Claude Code 2.1.352 resumes workflow agents
   after a usage-limit reset (third week of resume-without-rerun); opencode 2.6.0 lets sessions message sessions.

   **Upstream signals to track (2026-12-11):** no Python release in the window. Unreleased on main: #6922 makes
   Graph fan-in input, ready batches, interrupt-resume order and saved state follow `add_node` order (was
   `PYTHONHASHSEED`-dependent), and #6417 vends `programmatic_tool_caller`, the first `_agent_tool_streamer.py` change
   since #6281, which refuses an inner call that needs approval (nested interrupts still not carried). #6483 rejects
   `toolUse` in user-role messages (inert for steering, check at the 1.70.0 readout). Watch python/v1.70.0 for both,
   and #7006/#6456 (per-agent context-manager archive isolation). a2a-python 1.4.1 fixes only; spec v1.0.1. Claude
   Code 2.1.345 resumes stopped workflows without re-running finished agents (Top 5 #4 this week). Our code: a
   personal assistant's copy degrades like a project harness (`routes.py:5966`), and `is_read_only` moved to
   `apis/shared/tools/read_only.py`. 9 new Spec sync rows; 44 earlier rows open, 0 fixed for the fourth week, and
   [2026-11-06]'s patterns-§4 row is already fixed in the doc.

   **Upstream signals to track (2026-12-04):** python/v1.68.0 and v1.69.0 left `strands/multiagent/`,
   `vended_tools/subagent`, interrupts and `PresetOptions` untouched (last changes still #6093 and #6281), so
   neither §4.2 verify-first has an answer and no §4 row retires. a2a-python 1.4.0 adds OTel and plugin hooks; the
   A2A spec stays at v1.0.1. Claude Code 2.1.333–337 adds per-agent stop inside a workflow, expiry notices for held
   cross-session messages, an `Interrupt` hook naming who stopped a turn, and workflow resume without re-running
   finished agents (references for workflow-runs §8, step 3 and handoffs §13 Q11). Our code: standing-thread task
   cards (ST.8) are the first headless handoffs (`run_agent_headless` + `handoff_context`), which de-risks
   workflow-runs step 3. 8 new Spec sync rows plus one re-listed (11-13 S6); none of the 21 earlier rows is fixed,
   so 30 rows now wait on one docs PR.

   **Upstream signals to track (2026-11-27):** python/v1.66.0 and v1.67.0 change nothing in Python
   `strands/multiagent/` beyond #6281's docstring. §4.2's two verify-firsts have no upstream answer, and no §4
   substrate row retires. #6088 merged and shipped in 1.67.0: the harness now uses the vended `make_subagent`,
   which removes §9 Q5's "#6088 is open" caveat. #5933's `sort_tools` shipped default `False`, but the PR says
   sorting will become the default (#5700 closed), so a flip stays a bump gate under `test_tool_config_order.py`.
   (#6536, stable MCP tool order, is TypeScript-only.) Watch next: `PresetOptions` leaving `api/needs-review`,
   and any `multiagent/_agent_tool_streamer.py` or `_InterruptState` change. Our code: workflow step 2 (prompt
   and checklist steps, version pinning) is built, and the patterns doc trails it by 11 new rows plus 10 still
   open from 11-13 and 11-20. Fold them into one docs PR.

   **Upstream signals to track (2026-11-20):** harness-sdk#6088 (the harness adopting the vended
   `subagent` tool, which bears on §9 Q5's builder leaning) and #6281 (the default builder passes
   neither hooks nor plugins to a child). #5933 adds `Agent(sort_tools=…)` default `False`; a later
   default flip would rewrite every live session's prefix once, so treat it as a bump gate
   (`test_tool_config_order.py` guards the order today).

2c. **Token counting for the context breakdown — standing watch (added 2026-12-28)**

   The context meter's system / tools / messages split needs a native token count. Bedrock refuses to count
   newer Claude models, so for those we show an **estimate**: Sonnet 4.6's count, scaled (system ×1.4, tools
   ×1.25). It is display only, so `prefixTokens`, long-TTL pricing and compaction read "not tracked" on every
   current Claude. This is a **subtraction** item: real counts delete the estimate and give those three their
   data back.

   | Ours | Retired by |
   |---|---|
   | `proxy_count_tokens` / `proxy_count_available` in `core/bedrock_count_tokens.py`; `_estimate_split`, `_estimated_breakdown` and the `_PROXY_*_RATIO` constants in `session/hooks/context_attribution.py` | `bedrock-runtime` CountTokens accepting the curated models. **No code is needed to benefit:** the real model is always asked first. Then delete the estimate |
   | The same, by another route | `bedrock-mantle`'s `/anthropic/v1/messages/count_tokens` serving the curated models **in us-west-2**. Needs a Messages-shaped body and Mantle signing on the runtime role. Not worth a cross-region hop to us-east-1 for a few percent |
   | `PROXY_COUNT_MODEL_ID` in `app_api/v1/count_tokens.py` (the coding-tool gateway's proxy count, unscaled) | Either of the above |
   | No breakdown at all on the OpenAI surfaces | `review-queue.md` ▸ [2026-09-21] "Re-enable context attribution on the OpenAI surfaces", with its own probe |

   Each run, answer:
   - **Did support change?** Measure it, don't read it. Free, a few seconds, runs no model:

         cd backend
         AWS_PROFILE=dev-ai uv run python scripts/probe_bedrock_count_tokens.py

     Exit 1 is a finding: queue it, and update the script's `KNOWN` in the PR that acts on it. Exit 2, or no
     credentials, is "not probed", never "still unsupported"; say so in Sources Scanned.
   - **Was a new Claude curated?** Add its base id to the script's `MODELS`. If it brings a new tokenizer, the
     two ratios need re-measuring against billed usage.
   - **Strands:** does the candidate release change `BedrockModel.count_tokens`, `_SKIP_COUNT_TOKENS_MODELS`
     (a private name we import), or add a per-part usage breakdown or a Mantle counter? A renamed skip list is
     a bump gate.
   - **Bedrock and AgentCore:** does Converse `usage`, or AgentCore observability, now report tokens by
     system / tools / messages? That would beat every counter here, because it is the billed number.
   - **Status 2026-12-28:** Runtime CountTokens (us-west-2) counts Haiku 4.5 and Sonnet 4.6 only. Mantle counts
     Haiku 4.5 in us-west-2, and Haiku 4.5, Opus 4.8, Sonnet 5 and Opus 5.5 in us-east-1. Sonnet 5.5, Sonnet
     5.6, Haiku 5.5 and Opus 5.6 are counted nowhere on Bedrock. Estimate against billed on our base prompt
     and six tools: system 2,841 / 2,897, tools 5,891 / 5,925.
   - **Status 2027-01-01:** **not probed** (the dev sign-in had expired, exit 2). By reading only: the Sonnet 5.6 card
     still says Runtime CountTokens is not supported, no per-part usage was announced, and python/v1.72.0 changes
     nothing in `strands/models/`, so `_SKIP_COUNT_TOKENS_MODELS` is unchanged.
