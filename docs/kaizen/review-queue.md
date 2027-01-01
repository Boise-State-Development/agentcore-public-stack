# Kaizen Review Queue

Items added by `kaizen-research`, consumed by `kaizen-review-prep`.

## Open
<!-- Newest at top. -->

### [2027-01-01] Send AgentCore Identity's `completion_code` when a connector sign-in finishes
- **Source**: research/2027-01-01.md ▸ Top 5 #1; https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/oauth2-authorization-url-session-binding.html; botocore 1.45.10
- **Surface**: cross-cutting (`apis/app_api/connectors/routes.py:187,405`; `oauth-complete.page.ts:221,295`; iOS `Connectors.swift:160`, `AgentCoreClient.swift:429`; boto3/botocore pins)
- **Effort × Impact**: L–M × H
- **Subtracts**: no: addition, justified because AWS will require it
- **Notes**: AWS is enforcing this gradually and gives no date. Once enforced, a sign-in completed without the code fails, which our route returns as a 502. Keep the new field optional for iPhone builds already installed. Needs botocore 1.45.10 or later; the pinned 1.43.103 rejects the parameter. The code is a secret: never log or store it. First check, a few minutes: does a dev sign-in's `/oauth-complete` URL already carry `completion_code`?
- **Status**: open

### [2027-01-01] Confirm our Google Cloud project counts as internal under Google's 2027-02-01 agent rules, and document it for other deployments
- **Source**: research/2027-01-01.md ▸ Top 5 #2; https://developers.google.com/workspace/guides/quota-usage-tiers
- **Surface**: cross-cutting (Google Cloud console check; docs-site note; no code expected)
- **Effort × Impact**: L × M
- **Subtracts**: no: addition, justified by a dated external rule
- **Notes**: from 2027-02-01, external AI agents must use Google's MCP servers or its command-line tool. Internal use may keep calling REST, as `google_drive.py` (two adapters) and `meeting_tasks.py` do. Billing and quota enforcement start 2027-04-01. Not read: the Workspace AI Tools Addendum, which starts on 2027-02-01 too.
- **Status**: open

### [2027-01-01] Apply the Spec sync backlog in one docs PR, and stop repeating our pinned version in specs
- **Source**: research/2027-01-01.md ▸ Top 5 #3
- **Surface**: docs (`docs/specs/`, six files)
- **Effort × Impact**: L–M × M
- **Subtracts**: yes: about 40 queued rows (28 older, 12 new), and the pin rows that the 1.69, 1.70 and 1.71 bumps each made stale
- **Notes**: point to `backend/pyproject.toml` for what we run; keep "new in 1.71.0" style facts; name symbols, not line numbers.
- **Status**: open

### [2027-01-01] Strands bump to 1.72.0, and finish the dev checks 1.71.0 still owes (#2937)
- **Source**: research/2027-01-01.md ▸ Top 5 #4; scoping/strands-1-72-0-readout.md; https://github.com/strands-agents/harness-sdk/releases/tag/python/v1.72.0
- **Surface**: backend (`backend/pyproject.toml`, `uv.lock`, the two scheduled-runs Lambda requirement files)
- **Effort × Impact**: L × L–M
- **Subtracts**: no: a dependency bump
- **Notes**: no gates and no code change. It adopts clean-up after a voice session fails to start (#7589). 138 voice, golden-request and pairing tests pass on both wheels. Owed: the full suite, the smoke interrupt/resume rows, and one real voice session on dev. Follows [2026-12-25] "Strands bump to 1.71.0", merged in #2938.
- **Status**: open

### [2027-01-01] Show live progress from connector tools (`progress_callback` → `agent_status`)
- **Source**: research/2027-01-01.md ▸ Top 5 #5; https://github.com/danny-avila/LibreChat/releases/tag/v0.9.0
- **Surface**: cross-cutting (`external_mcp_client.py:440`, `gateway_mcp_client.py:273,335`, `hooks/agent_status.py`, the SPA tool rail)
- **Effort × Impact**: M × M
- **Subtracts**: no: addition, justified because it is live-only and adds no tokens
- **Unlocks**:
  - "5 of 12" on a long connector call instead of a spinner
  - a visible difference between a slow tool and a stuck one
- **Notes**: first find out whether any connected server reports progress; if none does, stop. The callback doesn't say which call it belongs to, so parallel tools need a design. The terminal and iPhone apps must ignore the new phase.
- **Status**: open

### [2027-01-01] Spec sync: multi-agent-patterns.md §3, §4.2, §10 (pin 1.71.0; corrects the 12-25 pin entry and the 12-18 §4.2 entry)
- **Source**: research/2027-01-01.md ▸ Spec sync row 1
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: multi-agent-patterns.md §3 (`:61`), §4.2 (`:137`), §10 (`:347`) — **corrects the 12-25 pin row and the 12-18 §4.2 row**
- **Stale**: "`strands-agents==1.65.0` ships `strands.multiagent`"; "In our pinned 1.65.0:"; "Pinned `strands-agents==1.65.0`"
- **Evidence**: `backend/pyproject.toml:77` (1.71.0, `5be93f781`); #7630
- **Proposed**: Drop the version from §3 and §10 and point to `backend/pyproject.toml`. In §4.2, list each change by the release that shipped it: the 12-18 bullet headed "*New in 1.70.0:*", then "*New in 1.71.0:* `GraphBuilder.set_max_concurrency` (#7287). A paused Graph or Swarm given a new task starts clean (#7198). Closing a stream early closes its child agents too (#5347). A registry follows its MCP clients' tool-list changes (#7146); `pin_mcp_tool_lists` turns that off for agents built by `base_agent.py`, so a child built any other way must call it too. *New in 1.72.0:* a fresh Swarm run clears `shared_context` (#7630)."
- **Status**: open

### [2027-01-01] Spec sync: agent-handoffs-and-consults.md §4.9 (Swarm shared context)
- **Source**: research/2027-01-01.md ▸ Spec sync row 2
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: agent-handoffs-and-consults.md §4.9 (`:1055–1060`)
- **Stale**: "still true at the pinned 1.70.0 (`SharedContext`, `strands/multiagent/swarm.py:134`)"; "It lasts for one `Swarm` run in one" process
- **Evidence**: `swarm.py:135`, `:324`, `:511` in the 1.71.0 wheel
- **Proposed**: "still true at 1.71.0 (`SharedContext` in `strands/multiagent/swarm.py`)"; "It lives in one process, on the `Swarm` instance. Until 1.72.0 (#7630) a reused instance carried it into the next run."
- **Status**: open

### [2027-01-01] Spec sync: workflow-runs.md §11 (shared document prefix measured)
- **Source**: research/2027-01-01.md ▸ Spec sync row 3
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: workflow-runs.md §11 (`:330–332`)
- **Stale**: "⚠️ whether prompt steps can share a cached document prefix is still to be measured"
- **Evidence**: `multi-agent-patterns.md:432`; `workflow-designer.md` §21.1
- **Proposed**: "and prompt steps do share a cached document prefix: with the document first, a cachePoint after it and one warm call, 16 of 16 branches read it (measured 2026-11-21, `workflow-designer.md` §21.1)"
- **Status**: open

### [2027-01-01] Spec sync: workflow-runs.md §6.2 (`handoff_context` built)
- **Source**: research/2027-01-01.md ▸ Spec sync row 4
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: workflow-runs.md §6.2 (`:196–197`)
- **Stale**: "a `handoff_context` passthrough on `run_agent_headless`, like the `file_upload_ids` passthrough the eval harness added;"
- **Evidence**: `a832a3e3a`; `apis/shared/harness/runner.py`
- **Proposed**: "*(built 2026-12 for standing-thread task cards, ST.8)* a `handoff_context` passthrough on `run_agent_headless`;"
- **Status**: open

### [2027-01-01] Spec sync: multi-agent-patterns.md §11.3 (`document_extract` shipped)
- **Source**: research/2027-01-01.md ▸ Spec sync row 5
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: multi-agent-patterns.md §11.3 (`:404`)
- **Stale**: "In development (`DOCUMENT_EXTRACT_ENABLED`), with gaps G1 and G2"
- **Evidence**: `feature_flags.py:1805`; default on since 1.41.0
- **Proposed**: "Shipped, default on since 1.41.0 (`DOCUMENT_EXTRACT_ENABLED=false` opts out). G1 is answered for workflows by checklist steps; G2 is open"
- **Status**: open

### [2027-01-01] Spec sync: personal-assistants.md §8.1 (why a page)
- **Source**: research/2027-01-01.md ▸ Spec sync row 6
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: personal-assistants.md §8.1 (`:377`)
- **Stale**: "The thread is made by its first post (§4.4), so a user who finishes onboarding in the afternoon has no thread until the next morning, and would have nowhere to change a source or fix a sign-in."
- **Evidence**: `85ef4af04`; §8.2 of the same doc
- **Proposed**: "When this was decided the thread was made by its first post, so an afternoon setup left no thread until morning. Setup now starts it with a hello (§8.2), but the page stays:" (keep the next sentence)
- **Status**: open

### [2027-01-01] Spec sync: personal-assistants.md §8.1 table (Thread row)
- **Source**: research/2027-01-01.md ▸ Spec sync row 7
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: personal-assistants.md §8.1 table, Thread row (`:382`)
- **Stale**: "Before the first post it says the first brief starts the thread"
- **Evidence**: `assistant.page.ts:89`; §8.2
- **Proposed**: "With no thread (setup couldn't start one, or it was deleted) the page offers **Start chatting** (§8.2)"
- **Status**: open

### [2027-01-01] Spec sync: personal-assistants.md §8 (iOS Today)
- **Source**: research/2027-01-01.md ▸ Spec sync row 8
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: personal-assistants.md §8, iOS "As built" (`:336`)
- **Stale**: "then \"Your assistant is ready\" until the first post"
- **Evidence**: `ios/AgentCore/TodayView.swift:163`; `85ef4af04`
- **Proposed**: "then \"Your assistant is ready\" while there is no thread. Setup now starts one (§8.2), so Today normally opens on the hello"
- **Status**: open

### [2027-01-01] Spec sync: chief-of-staff-thread.md §4.2 (`title`)
- **Source**: research/2027-01-01.md ▸ Spec sync row 9
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: chief-of-staff-thread.md §4.2, `title`
- **Stale**: "the Agent's or project's display name, for the list and the Today view"
- **Evidence**: `44eff164d`; `scheduled_runs_worker/worker.py:428`
- **Proposed**: "the project's or personal assistant's name, else the first posting schedule's label. For an assistant, `GET /threads` answers with the current name and stores it when stale (`personal-assistants.md` §8.2)"
- **Status**: open

### [2027-01-01] Spec sync: chief-of-staff-thread.md §6.1, §4.1 (compaction ceiling)
- **Source**: research/2027-01-01.md ▸ Spec sync row 10
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: chief-of-staff-thread.md §6.1 (`:230`); §4.1 item 4 (`:62`) repeats the figure
- **Stale**: "On Haiku 5.5 that is a 50k-token input ceiling; on a larger-window model it is up to 100k (`compaction_policy.py`)."
- **Evidence**: `compaction_policy.py` `over_fixed_prefix`; `compaction_settings/models.py:66–67`; `d8b4cb0db`
- **Proposed**: "At the standard level, Haiku 5.5's ceiling is 50k input tokens, raised when the fixed prefix is large (to the prefix plus twice the floor). On a larger-window model it is up to 100k. With `COMPACTION_SETTINGS_ENABLED` (on in dev) the admin's or user's level moves it (`compaction-threshold-settings.md`)."
- **Status**: open

### [2027-01-01] Spec sync: chief-of-staff-thread.md §10.2 (#2609 merged)
- **Source**: research/2027-01-01.md ▸ Spec sync row 11
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: chief-of-staff-thread.md §10.2 (`:552`)
- **Stale**: "which PR #2609 scopes to short-interval watch runs (`static_prefix_ttl: \"1h\"` from the worker; open at the time of writing). At a 30-minute cadence it would turn"
- **Evidence**: #2609 merged 2026-12-01; `worker.py:1219–1221`
- **Proposed**: "which PR #2609 (merged 2026-12-01) applies to short-interval watch runs (`static_prefix_ttl: \"1h\"` from the worker). At a 30-minute cadence it turns"
- **Status**: open

### [2027-01-01] Spec sync: chief-of-staff-thread.md line references
- **Source**: research/2027-01-01.md ▸ Spec sync row 12
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: no: keeps a living spec true
- **Where**: chief-of-staff-thread.md line references (§4.1, §4.4, §10.2, §10.3)
- **Stale**: "`routes.py:1381-1393`", "`routes.py:5012-5029`", "`routes.py:1257-1270`", "`routes.py:6483`", "`turn_based_session_manager.py:1647`", "`harness/runner.py:368-374`", "`core/model_config.py:420-436`", "`scheduled-runs-construct.ts:236-251`"
- **Evidence**: The code described is no longer at those lines
- **Proposed**: Name the symbols instead: `_build_watch_report_tools`, the `watch_report_tools` cache exclusion, `is_headless_session`, `load_session_meta`, the fallback summary's `startswith("<")` check, the `status_code >= 400` branch, `effective_static_prefix_ttl`, sid `ScheduledRunSnapshotMemoryRead`
- **Status**: open

### [2026-12-25] Stop the turn when AgentCore Memory can't be read, instead of answering as a new conversation (SDK #786)
- **Source**: research/2026-12-25.md ▸ Top 5 #1; https://github.com/aws/bedrock-agentcore-sdk-python/issues/786 (fix PR #787 open)
- **Surface**: backend (`agents/main_agent/session/turn_based_session_manager.py:787,896`; the same reads in `apis/shared/sessions/messages.py`)
- **Effort × Impact**: L × H
- **Subtracts**: no: addition, justified because a failed read is silent today; delete it once a pinned SDK carries #787
- **Notes**: confirmed in the pinned 1.24.2 source: `read_agent` and `list_messages` catch every exception and return `None` / `[]`. Not reproduced on our stack, and the rate is unmeasured, so first count "Failed to list messages" and "Failed to read agent" in the prod logs. Separate from [2026-08-14] #564, where the read succeeds but misses the event.
- **Status**: open

### [2026-12-25] Strands bump to 1.71.0, with MCP tool swapping kept off (#7146)
- **Source**: research/2026-12-25.md ▸ Top 5 #2; scoping/strands-1-71-0-readout.md; https://github.com/strands-agents/harness-sdk/releases/tag/python/v1.71.0
- **Surface**: backend (`backend/pyproject.toml`, `uv.lock`, `agents/main_agent/tools/tool_name_conflicts.py`, `integrations/mcp_apps.py:891`, `integrations/gateway_mcp_client.py:95`)
- **Effort × Impact**: L–M × M
- **Subtracts**: no: a dependency bump plus one guard
- **Unlocks**:
  - upstream model info for Claude Opus 5.6 and Sonnet 5.6 (#7447)
  - model and tool generators closed at once when a turn is abandoned (#5347), only after we close `agent_stream` ourselves
  - a client for a self-hosted Decider (#7313; decision-primitive §5.5 criterion 5)
- **Notes**: Gate 1: 1.71.0 swaps an agent's MCP tools before the next model call when a server announces a list change, which rewrites `toolConfig` and skips our name checks. Reproduced on both wheels, and on 2026-12-26 through our real client against a live local server, where wrapping the client in `NameExcludingToolProvider` stops it. Full suite on 1.71.0: 3 failures, all in tests (`test_retry_end_to_end.py:110,131`, `test_voice_agent.py:175`). Golden requests are byte-identical and the benchmark adds about 0.03 ms per model call. Still owed: the dev smoke rows and one voice session. Not urgent.
- **Status**: open

### [2026-12-25] Re-price the online-evaluation spec (#2173) at the published AgentCore rate, then merge or close it
- **Source**: research/2026-12-25.md ▸ Top 5 #3; https://aws.amazon.com/bedrock/agentcore/pricing/
- **Surface**: cross-cutting (the spec on PR #2173)
- **Effort × Impact**: L × M
- **Subtracts**: yes: a PR open since 11-19 and a re-price carried by three reviews
- **Unlocks**:
  - answer quality measured on live traffic
  - a quality column for the release ledger
- **Notes**: $0.50 per 1,000 orchestration tasks plus $0.20 / $1.00 per 1M tokens, against the spec's $2.40 / $12.00. About $0.01–$0.02 per sampled session instead of $0.05–$0.10. The 25% batch discount no longer applies. Replaces the #2173 part of [2026-12-18] "Settle the four month-old PRs"; #2122 from that entry merged 12-23.
- **Status**: open

### [2026-12-25] Probe field sets wider than 14 fields on Claude Sonnet 5.6
- **Source**: research/2026-12-25.md ▸ Top 5 #4; https://platform.claude.com/docs/en/models/sonnet-5-6/migration-guide
- **Surface**: backend (`apis/shared/extraction/field_sets.py:91`, `extractor.py:346`)
- **Effort × Impact**: L × M
- **Subtracts**: yes, if it holds: the 14-field cap on that model
- **Unlocks**:
  - a whole intake form or award notice in one field set
- **Notes**: a dev probe only, at 14 / 20 / 30 / 40 fields. The guide describes Anthropic's API, and Bedrock compiles its own grammars. Also record what a schema mismatch returns on Bedrock: the guide says an error, and `_should_fall_back` may not recognise it.
- **Status**: open

### [2026-12-25] Retire the idle-compaction build ([2026-11-03]); log a decline
- **Source**: research/2026-12-25.md ▸ Top 5 #5; https://github.com/anomalyco/opencode/pull/74413; #2039
- **Surface**: docs (`docs/kaizen/decisions.md`)
- **Effort × Impact**: L × L–M
- **Subtracts**: yes: an unbuilt background job, its flag, and the [2026-11-03] entry
- **Notes**: #2039 re-sized the lossless share to $30–$90 over 28 days, against the entry's ~$227 a month. opencode built idle compaction, measured it, and removed it on 12-22. Re-open only if post-expiry spend grows or the lossless share is re-measured above the job's cost.
- **Status**: open

### [2026-12-25] Spec sync: multi-agent-patterns.md §3, §4.2, §10 (use 1.70.0; corrects four 12-18 entries)
- **Source**: research/2026-12-25.md ▸ Spec sync row 1
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: four [2026-12-18] entries whose proposed text says 1.69.0
- **Notes**: once the 1.71.0 bump merges, use 1.71.0 and drop "candidate". Before it, the pin is 1.70.0 (`backend/pyproject.toml:77`, #2903). Apply these with the 12-18 entries, using the text in the research doc, which also adds a 1.71.0 candidate line to §4.2.
- **Status**: open

### [2026-12-25] Spec sync: agent-handoffs-and-consults.md §4.0 (Task)
- **Source**: research/2026-12-25.md ▸ Spec sync row 2
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: "Reserved for Shared Projects. Not used by this feature" (`:191`)
- **Notes**: standing-thread tasks now use the word: `/tasks`, `TASKREF#` (#2927). Full text in the research doc.
- **Status**: open

### [2026-12-25] Spec sync: chief-of-staff-thread.md §9.4 (`fileUploadIds` on Run)
- **Source**: research/2026-12-25.md ▸ Spec sync row 3
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: "run {agentId?, prompt?}" (`:426`)
- **Notes**: add `fileUploadIds?` and the note on step 4 (§9.12). Evidence: `apis/app_api/handoffs/routes.py:446,537`.
- **Status**: open

### [2026-12-25] Spec sync: chief-of-staff-thread.md §9.7 (landing signals)
- **Source**: research/2026-12-25.md ▸ Spec sync row 4
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: "Approved, edited before running, and Not now become landing signals" (`:456`)
- **Notes**: add "already done", and say a user-added task is not a signal. Evidence: `apis/shared/threads/tasks.py:245–249`.
- **Status**: open

### [2026-12-25] Spec sync: chief-of-staff-thread.md §9.6 (iOS task sheet)
- **Source**: research/2026-12-25.md ▸ Spec sync row 5
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: "Approve opens a sheet with the prompt in an editable text view and Run." (`:451`)
- **Notes**: Start is one tap; Edit instructions opens `TaskOfferSheet` (`71c675502`).
- **Status**: open

### [2026-12-18] Settle the four month-old PRs: #2173, #2129, #2123, #2122
- **Source**: research/2026-12-18.md ▸ Top 5 #3; `gh pr list --base develop` (only these four open, 29–30 days old; #2122/#2123 `CONFLICTING`)
- **Surface**: cross-cutting (online-eval spec, KB ingestion concurrency, eval golden set and quota)
- **Effort × Impact**: L × L–M
- **Subtracts**: yes: the whole stale open-PR list, and #2173's re-price, carried by the 12-04 and 12-11 reviews
- **Notes**: one decision each in one sitting. #2129 is mergeable. Rebase or close #2122/#2123. Re-price #2173 or close it with a recorded decline.
- **Status**: open
- **Status 2026-12-25 (review)**: #2122 merged 12-23. #2173 has its own [2026-12-25] entry. Left here: merge or close #2129, and rebase or close #2123.

### [2026-12-18] Persist MCP App view state (ext-apps v2.2.0 `ui/set-view-state`)
- **Source**: research/2026-12-18.md ▸ Top 5 #5; https://github.com/modelcontextprotocol/ext-apps/releases/tag/v2.2.0
- **Surface**: frontend + backend (`frontend/ai.client/src/app/session/services/mcp-apps/mcp-app-bridge.ts`, `mcp-app-protocol.ts`; a row next to `apis/shared/mcp_apps/ui_resource_store.py`)
- **Effort × Impact**: M × M
- **Subtracts**: no: addition, justified because an App loses its state on every reload today and the spec now defines how to keep it
- **Unlocks**:
  - MCP Apps that survive reload and a device switch
  - a base for `_meta.ui.entrypoints` and the new display-mode metadata (#845)
- **Notes**: display-only, so nothing reaches the model. Spec the size cap, `(user, session)` owner scoping and TTL first.
- **Status**: open

### [2026-12-18] Spec sync: multi-agent-patterns.md §4.2 (Strands 1.70.0 multi-agent changes; supersedes [2026-11-03] §4 #5306)
- **Source**: research/2026-12-18.md ▸ Spec sync row 4; harness-sdk #5476, #6922, #4423, #4307, #6417, #6820 (python/v1.70.0)
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: new bullet after `:163` (the §10 trigger at `:349` fired). Text in the research doc's Spec sync table, row 4. The [2026-11-03] entry wrongly credited 1.63.0 with Python Graph/Swarm limits; #5476 is the first Python port, so review-prep can resolve that entry as superseded.
- **Status**: open

### [2026-12-18] Spec sync: multi-agent-patterns.md §6.3 (tool order)
- **Source**: research/2026-12-18.md ▸ Spec sync row 5; `0da1a75b2` (`Agent(sort_tools=True)`)
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: `:241–242` "Sub-agent tool specs come from the pinned versions, in a stable order" → "…from the pinned versions, and the factory sends `toolConfig` in tool-name order (Strands `sort_tools`, `0da1a75b2`), so a sub-agent tool keeps its place as long as its name is stable"
- **Status**: open

### [2026-12-18] Spec sync: agent-handoffs-and-consults.md §11 PR-0.2 (workflow-step refusals)
- **Source**: research/2026-12-18.md ▸ Spec sync row 6; `apis/shared/handoff/turn.py:505–530`; `inference_api/chat/routes.py:7963–7975`; `83e66720e`, `49578165d` (#2822)
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: append to `:1937–1939`: "Two cases are refused before any model call, both workflow steps: a step whose `agentVersion` is not the run's (`HANDOFF_VERSION_MISMATCH_MESSAGE`), and a step of a locked workflow sent other words than its request or an edited card (`HANDOFF_REQUEST_LOCKED_MESSAGE`, #2822)."
- **Status**: open

### [2026-12-18] Spec sync: workflow-runs.md §19 W.1 (locked request on approve)
- **Source**: research/2026-12-18.md ▸ Spec sync row 7; `app_api/handoffs/workflow_runs.py:878`; `workflow-designer.md:247–248`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: append to `:525–526`: "For a run whose workflow locks its request (`requestLocked` on the run's `workflow`, #2822), approve ignores every request edit, shared or per step."
- **Status**: open

### [2026-12-18] Spec sync: workflow-designer.md header Status (12-11 → 12-14 work)
- **Source**: research/2026-12-18.md ▸ Spec sync row 8; #2822 (`473f86621`), #2863 (`898e08f6c`), #2862 (`b918c53ef`), #2861 (`fa18bcd35`)
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: `:3`, insert before "A `script` step kind is proposed…": "2026-12-11: a locked request (`request_locked`, #2822), held by run create, approve and `HandoffTurn` acceptance. 2026-12-14: renamed Lock the start, which also locks the chat box until Start (#2863, client only); Share always shares the workflow's Agents (#2862); a new workflow's link is named from its title (#2861)."
- **Status**: open

### [2026-12-11] Resume a stopped workflow run: re-run only its open or stopped steps
- **Source**: research/2026-12-11.md ▸ Top 5 #4; https://github.com/anthropics/claude-code/releases/tag/v2.1.345; https://github.com/assistant-ui/assistant-ui/releases/tag/%40assistant-ui/react%400.15.40
- **Surface**: backend + frontend (`apis/shared/handoff/runs.py`, `/sessions/{id}/workflow-runs`, the run card; `docs/specs/workflow-runs.md` §8)
- **Effort × Impact**: M × M
- **Subtracts**: no — addition, justified because a stopped run today means a new run that re-pays every finished step's model calls, document cache writes and sheet review
- **Unlocks**:
  - recovery from a quota stop, timeout or mistaken Stop partway through a multi-Agent run
  - a base for workflow-runs step 3 (runs on the server), where a restart must resume, not replay
- **Notes**: keep `done` steps and outputs; re-check approval, pins and access as run create does; prompt/checklist steps already claim `open → running` conditionally. Spec as a §8 addition first.
- **Status**: open

### [2026-12-04] One Activity view: schedules, watchers, waiting runs and open task cards in one list
- **Source**: research/2026-12-04.md ▸ Top 5 #5; https://openai.com/index/bringing-dots-to-more-people-in-chatgpt/; https://github.com/anomalyco/opencode/releases/tag/v2.4.3; https://linear.app/changelog/2026-12-03-linear-documents
- **Surface**: frontend + app-api (one read over schedules, `SCHEDRUN#`, inbox waiting rows and open `HANDOFF#` task cards); later iOS Today
- **Effort × Impact**: M × M
- **Subtracts**: no — addition, justified because the pieces exist and are spread across Schedules, the bell, threads and conversations
- **Unlocks**:
  - the "what is my agent doing" surface for the chief-of-staff direction
  - a home for a dry-run ("nothing writes") button on a watch schedule, which `HeadlessActionAudit` and the write gate make cheap
- **Notes**: no new rows and no turn-path change; behind the existing proactive-runs flags.
- **Status**: open
- **Status 2026-12-25 (review)**: #2927 built the task half for one standing thread (a Tasks panel on web, a tab on iOS). Re-scope to what it doesn't cover when this falls due, 2027-01-08.

### [2026-12-04] Spec sync: workflow-runs.md §2
- **Source**: research/2026-12-04.md ▸ Spec sync row 1; `a832a3e3a`; `apis/shared/harness/runner.py:227,359`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: workflow-runs.md §2 (`:89`): "Step 3's server-side runs. It has no `handoff_context` parameter today" → "Step 3's server-side runs. It takes `handoff_context` since ST.8 (2026-12, `chief-of-staff-thread.md` §9.4), so a target's first turn runs headlessly through `HandoffTurn`"
- **Status**: open

### [2026-12-04] Spec sync: workflow-runs.md §14 step 3
- **Source**: research/2026-12-04.md ▸ Spec sync row 2; as above
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: workflow-runs.md §14 step 3 (`:386`): "3. **Runs on the server.** The executor, the `handoff_context` passthrough, the two verify-firsts in §6.2." → "3. **Runs on the server.** The executor and the two verify-firsts in §6.2. (The `handoff_context` passthrough was built for standing-thread task cards, ST.8.)"
- **Status**: open

### [2026-12-04] Spec sync: agent-handoffs-and-consults.md §4.6
- **Source**: research/2026-12-04.md ▸ Spec sync row 3; `a832a3e3a`; `app_api/handoffs/routes.py:437`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: agent-handoffs-and-consults.md §4.6 (`:855–856`): "F1 has shipped as `run_agent_headless`, and it accepts an existing `session_id`, so this is now wiring, not a new primitive. Phase 2c (§9.5) would be its first caller that continues a conversation." → append: "*(2026-12:)* The first durable handoffs are standing-thread task cards: `POST …/handoffs/{handoffId}/run` claims a suggested card (`runClaimedAt`), and the worker runs the target's first turn with `run_agent_headless(…, handoff_context, run_mode=\"task\")` (`chief-of-staff-thread.md` §9.4). Handoffs the user starts still run in the tab."
- **Status**: open

### [2026-12-04] Spec sync: agent-handoffs-and-consults.md §3
- **Source**: research/2026-12-04.md ▸ Spec sync row 4; `runner.py:214,227`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: agent-handoffs-and-consults.md §3 (`:145–146`): "It takes an optional `session_id`, so it can continue a conversation rather than only start one. (Phase 2c.)" → "…rather than only start one, and (since ST.8) optional `handoff_context` and `run_mode`. (Phase 2c; task cards.)"
- **Status**: open

### [2026-12-04] Spec sync: agent-handoffs-and-consults.md §4.4
- **Source**: research/2026-12-04.md ▸ Spec sync row 5; `apis/shared/threads/tasks.py`; `a832a3e3a`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: agent-handoffs-and-consults.md §4.4 (`:595`): "The handler writes `HANDOFF#` (`kind: \"suggested\"`), queues a `handoff_suggested` event" → add: "*(2026-12:)* `suggest_handoff` is no longer the only writer of `kind: \"suggested\"` rows. The scheduled-runs worker writes them from a watch run's `report` items onto a standing thread (at most two per run, `origin: {scheduleId, runId, itemKey}`, `chief-of-staff-thread.md` §9.3)."
- **Status**: open

### [2026-12-04] Spec sync: multi-agent-patterns.md §5
- **Source**: research/2026-12-04.md ▸ Spec sync row 6; ST.2 `e572c8487`, ST.8 `a832a3e3a`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: multi-agent-patterns.md §5 (`:190–191`): "A schedule that delivers into an existing conversation, instead of opening a new one, is a pipeline stage that runs on a clock (F2's missing case, noted in §4.8)." → append: "*2026-12:* standing threads built it for watch runs (`postToThread`, posts carried into the next user message), and task cards add the second hop: a scheduled run proposes a handoff that runs headlessly once approved (behind `STANDING_THREADS_ENABLED`, off by default)."
- **Status**: open

### [2026-12-04] Spec sync: multi-agent-patterns.md §10 staleness table
- **Source**: research/2026-12-04.md ▸ Spec sync row 9; handoffs Phase 0 through PR-0.4a, deliveries, task cards
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: multi-agent-patterns.md §10 staleness table (`:350`) — **re-listed** from 11-13 (S6), dropped from last week's list without being fixed: "Handoffs, deliveries, consults and messages are unbuilt" → "Consults and messages between conversations are unbuilt (handoffs and deliveries are built: the handoffs spec's §2 table)"
- **Status**: open

### [2026-11-27] Re-target the hosted FastMCP servers at exactly 4.2.6, with listen streams off (supersedes [2026-11-20] "Move … to 4.2.x")
- **Source**: research/2026-11-27.md ▸ Top 5 #3; https://github.com/PrefectHQ/fastmcp/releases/tag/v4.2.5, /v4.2.4, /v4.2.6
- **Surface**: external MCP server repos (Lambda behind Gateway); a note in `docs/specs/mcp-elicitation.md`
- **Effort × Impact**: L × M
- **Subtracts**: yes: the tolerant multi-select normaliser branch, and the 11-20 item this replaces
- **Notes**: 4.2.5 serves `subscriptions/listen` by default and warns serverless hosts. Set `FASTMCP_ENABLE_SUBSCRIPTIONS_LISTEN=false` before import. 4.2.4 is the floor for the OAuth proxy fix (GHSA-78c8-3jhx-5mg7). 4.2.6 drops Authlib as a dependency, so grep the servers for direct `authlib` imports.
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §9 Q5 (harness-sdk#6088 merged)
- **Source**: research/2026-11-27.md ▸ Spec sync row 1; https://github.com/strands-agents/harness-sdk/pull/6088
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "the SDK side is still moving (harness-sdk#6088 is open, `PresetOptions` is labelled `api/needs-review`)" → "the SDK side is still moving (`PresetOptions` is labelled `api/needs-review`; harness-sdk#6088, the harness adopting the vended `subagent`, merged 2026-11-20 and shipped in 1.67.0)"
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §11.4 G3 (prompt steps built)
- **Source**: research/2026-11-27.md ▸ Spec sync row 2; `151790879`, `bb63f5c4e`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "Prompt steps are being built as that side call (§21.3 there)." → "Prompt steps are built as that side call and dev-validated (2026-11-22, behind `PROMPT_STEPS_ENABLED`, `workflow-designer.md` §21)."
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §11.4 G1 (checklist steps built)
- **Source**: research/2026-11-27.md ▸ Spec sync row 3; `ef3554b70`, `a0837f01b`, `8227e3505`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "§22 plans checklist steps" → "checklist steps (`workflow-designer.md` §22, built and dev-validated behind `CHECKLIST_STEPS_ENABLED`) run several field sets on one step"
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §11.4 G4 (`run_code` runs skill scripts)
- **Source**: research/2026-11-27.md ▸ Spec sync row 4; `2dfc2a842`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "they run only under the Word tools today (`WORD_SKILL_SCRIPTS_ENABLED`)." → "they run under the Word tools (`WORD_SKILL_SCRIPTS_ENABLED`) and, since 2026-11-21, `run_code` (`CODE_SANDBOX_ENABLED`), with LibreOffice behind `CODE_SANDBOX_OFFICE_ENABLED`."
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §7 and §10 ("No measured numbers yet")
- **Source**: research/2026-11-27.md ▸ Spec sync row 5; `workflow-runs.md` §19.1, `workflow-designer.md` §21.1
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: §7 → "Measured only for the cross-conversation row so far (`workflow-runs.md` §19.1; `workflow-designer.md` §21.1). The in-turn rows are directions to measure before any pattern ships." §10 → "The in-turn cost and TTFT directions in §7 are unmeasured"
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md §10 ("No prompt-panel fan-out exists")
- **Source**: research/2026-11-27.md ▸ Spec sync row 6
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: → "No builtin tool writes a PDF (prompt steps cover the panel since 2026-11-22)"
- **Status**: open

### [2026-11-27] Spec sync: multi-agent-patterns.md header, Related (workflow-runs is no longer a proposal)
- **Source**: research/2026-11-27.md ▸ Spec sync row 7; `workflow-runs.md:3`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: name `workflow-designer.md` beside `workflow-runs.md`: step 1 built; step 2 (agent, prompt and checklist steps, version pinning) built; all off by default.
- **Status**: open

### [2026-11-27] Spec sync: workflow-runs.md §6.4 (checklist steps built)
- **Source**: research/2026-11-27.md ▸ Spec sync row 8
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: append "*2026-11-22 (later):* checklist steps built and dev-validated (`workflow-designer.md` §22)."
- **Status**: open

### [2026-11-27] Spec sync: workflow-runs.md §13 (step 2 adds Runtime variables)
- **Source**: research/2026-11-27.md ▸ Spec sync row 9; `inference-agentcore-construct.ts:534,538,543`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "The Runtime needs no variable in steps 1 and 2" → step 1 needs none; step 2's prompt steps, checklist steps and version pinning each add a Runtime copy, written only while the whole chain is on.
- **Status**: open

### [2026-11-27] Spec sync: workflow-runs.md §14 item 2 (D.6–D.8 built)
- **Source**: research/2026-11-27.md ▸ Spec sync row 10
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "Prompt and checklist steps are decided after D.5." → "Prompt steps (D.6), checklist steps (D.7) and version pinning (D.8) followed, built and dev-validated by 2026-11-24."
- **Status**: open

### [2026-11-27] Spec sync: agent-handoffs-and-consults.md §4.2 (`handoff_context` fields)
- **Source**: research/2026-11-27.md ▸ Spec sync row 11; `apis/shared/handoff/turn.py:104,107,113`
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "`handoff_context: {handoffId, text}`" → "`handoff_context: {handoffId, text, fileIds?, agentVersion?}`" (`fileIds` from PR-0.4a §4.9; `agentVersion` from a pinned workflow step, `workflow-designer.md` §23). Also: the [2026-11-20] workflow-runs §0 Status item is fixed at `workflow-runs.md:3` and can be resolved.
- **Status**: open

### [2026-11-20] Lift the 365-day Memory expiry clamp to AgentCore's new 10-year limit, then re-scope the 90-day-cliff chores
- **Source**: research/2026-11-20.md ▸ Top 5 #1; https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-bedrock-agentcore-memory-10-year-retention/
- **Surface**: infrastructure (`config.ts:1374-1375` `AGENTCORE_MEMORY_EVENT_EXPIRY_MAX_DAYS`, `:2543`, `:3011`; `memory-construct.ts:82`) + ops (the [2026-10-07] archive-backfill and cliff-prune chores)
- **Effort × Impact**: M × H
- **Subtracts**: yes: the clamp, and the class of "Memory forgot what the archive kept" incidents for events written after the deploy; possibly the daily pruner
- **Unlocks**:
  - one retention number across Memory, the conversation archive and session rows, chosen per deployment
- **Notes**: the announcement names no field, so confirm the new maximum in the `AWS::BedrockAgentCore::Memory` schema first. Expiry is read when each event is written, so existing events keep their old expiry and the archive backfill still matters for them. Check storage cost before raising prod.
- **Status**: open

### [2026-11-20] Re-measure the V2 Runtime environment limit on dev (release notes say 4 KB) and update the guard
- **Source**: research/2026-11-20.md ▸ Top 5 #2; https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/release-notes.html (October entry)
- **Surface**: infrastructure (`runtime-environment-payload-guard.ts:33`, `RUNTIME_ENV_PAYLOAD_LIMIT_V2_BYTES = 2560`, "verified 2026-10-09"), CLAUDE.md Key Conventions, `docs/specs/agentcore-runtime-v2.md` §7
- **Effort × Impact**: L × M
- **Subtracts**: yes: about 1.5 KB of design pressure on every new Runtime flag. The derived-names manifest and the "written only while on" rule for in-development flags stay.
- **Notes**: one `UpdateAgentRuntime` on a throwaway V2 runtime with a ~3.5 KB environment settles it. The 2,560 figure came from AWS's own error message on 10-09, so the change may have landed after that.
- **Status**: open

### [2026-11-20] Test that an approval dies when a workflow-run step is edited after review
- **Source**: research/2026-11-20.md ▸ Top 5 #4; https://github.com/assistant-ui/assistant-ui/pull/10710; Pydantic AI `DeferredToolRequests.validated_args` (v2.71.0)
- **Surface**: backend (`app_api/handoffs/workflow_runs.py`, `apis/shared/handoff/runs.py`) + SPA (`handoff-review-sheet.component.ts`)
- **Effort × Impact**: L × M
- **Subtracts**: no: addition, justified because workflow runs is the first surface where a user edits a proposal before approving it (`workflow-runs.md:367`, `:593`), and W.4b/W.4c are still open
- **Notes**: propose → approve → edit a step → accept with the original approval must be refused and write nothing. Add the mirror SPA spec: an edit clears the approved state.
- **Status**: open

### [2026-11-20] Design note: cache-stable tool search, modelled on Pydantic AI's `ToolBridge`
- **Source**: research/2026-11-20.md ▸ Top 5 #5; https://github.com/pydantic/pydantic-ai/releases/tag/v2.71.0
- **Surface**: docs (`docs/specs/tool-search-token-bloat-strategy.md`), later backend tool registration
- **Effort × Impact**: M × M–H
- **Subtracts**: yes, if adopted: a per-user `toolConfig` that grows with every connected MCP server, and the prefix rewrite whenever a connection changes
- **Unlocks**:
  - dozens of connectors per user without paying for every schema on every call
- **Notes**: cover what stays constant in `toolConfig`, where discovered schemas land (history, append-only), how RBAC filters `tool_search`, and how `readOnlyHint` survives for concurrency. Size the prize with `scripts/measure_tool_spec_tokens.py` on a heavy-MCP user.
- **Status**: open

### [2026-11-13] One web-search spike, three arms: Gateway WebSearch vs. direct `InvokeWebSearch` vs. Web Answer
- **Source**: research/2026-11-13.md ▸ Top 5 #4; https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-bedrock-agentcore-web-search-api/; https://github.com/aws/bedrock-agentcore-sdk-python/releases/tag/v1.26.0
- **Surface**: backend + infrastructure (Gateway WebSearch target, `WebSearchDefaultsHook`, a candidate direct tool, IAM, catalog metering)
- **Effort × Impact**: M × M
- **Subtracts**: yes, if direct wins: a Gateway target and an MCP hop per search. **Supersedes [2026-11-06] "Spike AgentCore Web Answer against our WebSearch connector".**
- **Unlocks**:
  - domain and date filters enforced by the client, which the model can't widen
- **Notes**: `InvokeWebSearch` costs $7/1K (the same as the Gateway connector), is in six regions including us-west-2, and has no Gateway charge. The SDK's `WebSearchClient` needs bedrock-agentcore 1.26.0 and boto3 ≥ 1.43.127. A new tool name means a one-time `toolConfig` re-write and an RBAC catalog entry, so price both.
- **Status**: open
- **Status 2026-12-25 (review)**: the missing price is published: AgentCore Web Search is $7 per 1,000 queries, first 5,000 a month free. Still due 2027-01-08.

### [2026-11-06] Design note: single-iframe MCP Apps hosting, so Apps no longer require the mcp-sandbox stack
- **Source**: research/2026-11-06.md ▸ Top 5 #4; https://github.com/modelcontextprotocol/ext-apps/pull/717
- **Surface**: frontend + infrastructure (App frame component, `ui_resource.sandboxOrigin`, mcp-sandbox construct)
- **Effort × Impact**: M × M
- **Subtracts**: yes, if it lands: the sandbox stack as a hard requirement (it can stay as an option), and one iframe hop
- **Unlocks**:
  - MCP Apps on any deployment, including forks that never deploy the sandbox stack
- **Notes**: #717 merged 11-04 and isn't tagged yet; `basic-host`'s single-iframe example follows. Write the note once both land.
- **Status**: open

### [2026-11-06] Take `bedrock-agentcore` 1.25.4 in one step, never 1.25.0–1.25.2
- **Source**: research/2026-11-06.md ▸ Top 5 #5; https://github.com/aws/bedrock-agentcore-sdk-python/releases/tag/v1.25.3
- **Surface**: backend
- **Effort × Impact**: L × L
- **Subtracts**: yes: five releases of lag, and the risk of landing on releases whose span flush hangs streams in VPC mode
- **Notes**: 1.25.4 also preserves guardrail redactions in Memory. Run the smoke turn matrix once on dev for stream close and TTFT.
- **Status**: open

### [2026-11-03] Opus 5.5: the drop-block recovery cannot engage for us, so a binding 400 still fails the turn on an enforcing account
- **Source**: #1850 readout (strands-agents 1.62.0, harness-sdk#5171), then a live probe on dev the same evening
- **Surface**: backend (`agents/main_agent/core/model_config.py` `_shape_thinking_value` / `to_bedrock_config`, the curated Opus 5.5 row); later `session/hooks/prefix_fingerprint.py` and the `C#` row writer
- **Effort × Impact**: M × M (High on any account that enforces binding)
- **Subtracts**: no — it closes a turn-failure path the 1.62 bump was assumed to have closed
- **Unlocks**: compaction on every preserved-thinking model without a failed turn, on any account
- **Notes**:
  - **The retry can't fire for our requests.** Since 1.62.0, `BedrockModel._converse` retries a "block is bound to a different conversation" `ValidationException` with `drop_block`. But it builds the retry from `additionalModelRequestFields["thinking"]` (`_fields_with_drop_block` → `thinking_with_drop_block`), which returns `None` unless `thinking` is a dict. Our Opus 5.5 row declares only `max_tokens` + `effort`. Adaptive thinking is always on, and the curated row records that `thinking.type.disabled` 400s, so no `thinking` param is declared and none is sent. A binding 400 is therefore re-raised and fails the turn, exactly as before 1.62.
  - **dev does not enforce binding today.** Measured 2026-11-03 on dev, Opus 5.5 `us.*`, strands 1.63.0, $2.62:
    - A forced hard-ceiling cut summarized 8 turns and kept two assistant turns carrying signed `reasoningText` blocks: empty text, 788–1,192-char signatures, which Strands keeps for Claude (`_rejects_reasoning_block`).
    - The next request replayed them behind the rewritten prefix and returned 200.
    - The Runtime log group shows zero "bound to a different conversation", zero `drop_block` and zero `ValidationException`.
    - Prod's account is unverified, and the error text says "enforcing accounts" reject.
  - **Fix shape, to test first:** send an explicit adaptive `thinking` dict on Opus 5.5 (add `claude-opus-5-5` to `_BEDROCK_ADAPTIVE_THINKING_MARKERS` and declare it on the row), or set `block_binding: {prefix_mismatch_behavior: "drop_block"}` ourselves. Either changes `additionalModelRequestFields`, which is a one-time re-write of every live Opus 5.5 conversation's prefix: price it, and regenerate `tests/fixtures/bedrock_golden_requests.json` on purpose. Check prod read-only before deciding it's needed.
  - **Then attribution:** a `drop_block` call re-writes the prefix with **unchanged** fingerprint hashes, because the hashes never cover `additionalModelRequestFields`. Read `_drop_stale_thinking_model_id` off the model after the call (never in a `Before*` hook, for TTFT) and write a `thinkingDropBlock` marker, subtracted like `agentSwitched`/`modelSwitched`. The model instance is per `(session, user)` (`_create_cache_key`), so the flag never crosses conversations.
  - **Test-rig notes:**
    - Adaptive thinking skips trivial prompts ("number only" arithmetic gave 3–29 output tokens and no reasoning blocks), so use multi-step prompts.
    - The compaction ceiling is `min(window × 0.5, 100K)`, so a 1M window still compacts at 100K, with a 150K hard ceiling.
    - After a cut the trigger stays disarmed until input ≤ ceiling or ≥ hard ceiling, so force the second cut past 150K.
- **Status**: open (supersedes the earlier "attribute the drop-block re-write" framing, which assumed the retry could fire)
- **Status 2026-11-06**: the fix half **shipped** in branch `fix/opus-55-summarized-thinking-drop-block`. Opus 5.5 and Haiku 5.5 now send `thinking: {type: adaptive, display: summarized, block_binding: {prefix_mismatch_behavior: drop_block}}` plus the binding beta on every request (`_apply_thinking_binding`), so the drop-block path is set up front and no longer depends on Strands' retry.
  - **The feared re-write does not happen.** On dev, with signed `omitted` reasoning already in the history, going from no `thinking` dict to this one, and back, read every cached token and wrote none. Opus 5.5 read 51,361 and Haiku 5.5 read 49,936. Bedrock's cache key does not cover these fields while the thinking type stays adaptive. The measured cost of the rollout is $0.
  - **Summarized display also closes the silent-think timeout** (the "Agent force-stopped … Read timed out" turns). Opus 5.5's longest stream gap fell from 30.6 s to 7.1 s; Haiku 5.5 was silent for 45 s before. A replayed summary is not billed, since blanking its text gives the same next-turn input.
  - **Still open:** the attribution half (`thinkingDropBlock` on the `C#` row). It only matters once an enforcing account actually drops a block.

### [2026-11-03] `document_extract`: record which structured-output mechanism answered, before the feature is promoted
- **Source**: #1850 readout (strands-agents 1.63.0 `_native_output.py`)
- **Surface**: backend (`apis/shared/extraction/extractor.py`, the `document_extraction` event's `schemaEnforced`)
- **Effort × Impact**: L × M
- **Subtracts**: no — a guard on a contract the spec already states ("it is never silent")
- **Unlocks**: native structured output (`outputConfig`) as a second enforced path on models that cannot force a tool, e.g. Opus 5.5
- **Notes**: 1.63.0's `BedrockModel.structured_output` cascades forced → native → auto and swallows a mechanism's rejection to try the next. On the forced path our capacity errors still surface (they are not in Strands' forced-unsupported list), so `SchemaTooComplexError` survives. But where forced is skipped (`model_info` says `forcedToolChoice: false`, which is Opus 5.5) and native rejects the schema ("Schema is too complex", "Schemas contains too many"), Strands falls back to auto tool choice with only a `warnings.warn`, and our `schemaEnforced` would read `true` for a best-effort answer. Detect the mechanism (or the warning) and mark the run unenforced, or pin the extractor to the forced mechanism. `DOCUMENT_EXTRACT_ENABLED` is off everywhere, so no deployment is exposed yet. Fix before promotion
- **Status**: open

### [2026-11-03] Strategic read of strands-agents 1.62 + 1.63: what the new primitives let us build or delete
- **Source**: #1850 (the bump read the diff for breakage, not for opportunity)
- **Surface**: backend
- **Effort × Impact**: L × M
- **Subtracts**: possibly — candidates below
- **Unlocks**: see candidates
- **Notes**: candidates found in the wheel diff, none evaluated: `Model.model_info` / `model_info.json` as a second source for catalog limits and capabilities (with the caveat that its Sonnet 4.6 output limit is wrong, so never authoritative); native structured output as the extraction path on models that support it; request-wide Graph/Swarm limits (harness-sdk#5306) against the [2026-07-17] headless `Limits` item and handoffs §9.5; the public `strands.middleware` module against hooks we wrote as workarounds; `vended_tools` `read`/`write`/`edit`/`stop`; `InvocationContext` usage (request-wide, across sub-agents) against our per-call usage aggregation. Read the 1.62.0 and 1.63.0 release notes end to end, with both lenses
- **Status**: open
- **Status 2026-11-14**: the 1.62/1.63 candidates are evaluated in `scoping/strands-1-55-to-1-63-adoption-audit.md` (whole 1.55 → 1.63 window): `model_info` Watch, native structured output covered by the [2026-11-03] `document_extract` entry, request-wide limits Watch (refreshes [2026-07-17]), `strands.middleware` the seam for the concurrent-tools spike, `read`/`write`/`edit`/`stop` Decline, `InvocationContext` usage Watch for the first nested agent. Close at review.

### [2026-11-03] Spike idle-time compaction after the cache TTL
- **Source**: research/2026-11-03.md
- **Surface**: backend
- **Effort × Impact**: M × M
- **Subtracts**: no — addition only; justified only if `C#` rows show material post-gap re-write spend
- **Status**: open — **cost gate PASSED 2026-11-04** (`scoping/2026-11-04-idle-compaction-cost-replay.md`). Post-gap re-writes are 32.4% of prod spend; replaying 30 days through `backend/scripts/compaction_cost_replay.py`, an idle job at TTL expiry cutting 50k → 20k saves ~$268/month (−8.1%) and stays positive at 4× job cost, while a 1h TTL loses 3.1%. **Quality veto PASSED 2026-11-04** (same doc §5.2–5.3, ~$14 total): with production's summarizer, neither idle arm is worse than production in any family (paired McNemar, every p ≥ 0.25); `idle_50_30` is out (thrashes, 11.8 cuts/session). **Candidate: 75k trigger, 25k floor, ~$227/month (−6.9%).** Next is the build: an off-turn-path idle job behind an in-development flag.
- **Status 2026-11-13 (review)**: not built. #2039 (`docs/one-pagers/idle-return-context.md`) re-sized the lossless share of the $940/28d post-expiry spend to **~$30–90**, below this entry's $227/month candidate, and found **51% of that spend returns in 5–15 minutes**. reviews/2026-11-13.md ▸ #5 prices TTL-timed cache warming against the same replay before any build. Re-size this entry to #2039's range first.

### [2026-10-23] Price 1h cache writes from Bedrock's `cacheDetails` — contribute harness-sdk #5257, then delete the inference
- **Source**: research/2026-10-23.md ▸ Top 5 #3
- **Surface**: backend + upstream (`strands/models/bedrock.py` usage mapping; `apis/shared/costs/calculator.py:100-106`)
- **Effort × Impact**: L × M
- **Subtracts**: yes — the read-based inference of the 1h share and the `long_ttl_static_prefix_tokens` plumbing
- **Unlocks**: exact per-TTL write cost on `C#` rows, for judging the [2026-09-16] PR-5 1h-TTL decision
- **Notes**: confirm the `cacheDetails` shape on one live dev Converse call first (only seen via LibreChat #17208 and #5257's text).
- **Status**: open

### [2026-10-20] Evaluate Strands Decider as a measurement instrument first, starting with the §17.8 grader
- **Source**: session exploration 2026-10-20 (follow-up to the Vandalizer parity work, alongside `docs/one-pagers/research-admin-content-gap.md`) — **not** from a weekly research doc, so it has had no research-doc scrutiny. External: AWS announced Strands Decider 2B on 2026-10-01 ([InfoQ](https://infoq.com/news/2026/10/aws-strands-agents), [AWS Builder](https://builder.aws.com/content/3KkFqSBRfZxjCnMBYzIkGabGBWc/act-when-certain-ask-when-not-building-safer-ai-agents-with-local-decision-models), [The New Stack](https://thenewstack.io/aws-strands-decider-model/?p=22839054))
- **Surface**: `backend/scripts/` (the §17.8 measurement harness) first; `apis/shared/` interventions only if the measurement earns it
- **Effort × Impact**: L × M (grader only; the tool-approval use below is M × M and is **not** proposed yet)
- **Subtracts**: yes — the substring scorer in the §17.8 harness, whose own stated weakness is false negatives. Nothing in production changes
- **Unlocks**: a recall figure per trial instead of one bit, which is the first of the two scorer improvements `structured-extraction.md` §17.8 names ("an LLM-as-judge on a three-item rubric, which is cheap and the standard answer"). A validated grader is also the only honest route to trusting the model anywhere that matters
- **Notes**: Open-weight (Apache-2.0), Qwen3.5-2B-Base with the LM head replaced by a ~1M-parameter pointer head that scores supplied options and returns a confidence; three decision types (yes/no, pick-one, ordered score), no text generation. ~115 ms median on an RTX 3090, runs on CPU or Apple Silicon. Ships as a separate `strands-decider` package.
  **Why the grader and not production.** Offline in a script needs no endpoint, so the evaluation costs a dev box and nothing per month; production use needs a sidecar GPU endpoint, CPU inference inside a container already on a tight budget, or Bedrock custom model import if that architecture is supported. Measure before buying an endpoint to find out. Two sobering numbers: it answered **72.3% of 231 public JevBench tasks**, and AWS's own guidance is to validate 20–50 domain decisions before trusting a threshold.
  **The socket already exists in our pinned SDK.** `strands/interventions/` carries `InterventionHandler` (`before_tool_call`, `after_tool_call`, …) with `Proceed | Deny | Guide | Confirm | Transform` and a per-handler `on_error`; `strands/vended_interventions/hitl/` carries `HumanInTheLoop` plus a pluggable **`HumanInTheLoopClassifier`** whose default spends a full LLM call per tool call. `Confirm` without a `response` breaks out of the loop for external resume — the interrupt/resume plumbing we already have three times over (`tool_approval_required`, `user_question_required`, `browser_login_required`). That makes per-call approval on write-capable tools (GitHub writes, `my_skill_*`, browser actions) the obvious second use, at `before_tool_call` where the TTFT budget does not apply. Its open question is not latency but the `on_error` policy: unreachable decider → fail open or closed. That is a security decision for Phil, not a default.
  **Two refusals, recorded so they are not re-proposed.** (1) Nothing before the first token — the memory relevance cut (`MEMORY_RELEVANCE_SCORE = 0.4`, `constants.py:150`) looks like an ideal calibration target and is not: the preamble is 22–37 ms and 115–200 ms there is several hundred percent of it. (2) **A decider may gate an action, never compose the prompt** — model routing, compaction choices and context selection all decide what enters the cacheable prefix, and a probabilistic prefix re-writes 30k–150k tokens at the write premium. Both refusals generalize past this model.
  Note the venv on this machine is `strands` 1.57.2 while `pyproject.toml` pins 1.61.1; the intervention modules above were read from 1.57.2, so they are not new in the pin.
  **Update 2026-12-26: evaluate v2, not the 2B.** Decider v2 (2026-11-23, five Gemma 4 sizes) replaces the model described above: a 32,768-token window instead of 4,096, and 87.4% (E2B) to 93.1% (31B) on the same 231 JevBench tasks where the 2B got 72.3%. The case for the grader first is unchanged and stronger, because a whole answer now fits. E2B needs a 24 GB GPU or runs on CPU; the MLX path for Apple Silicon is v1 only. Before any use beyond a script, check the training-data licences. Facts, hosting costs and the "point, don't write" technique are in `docs/specs/decision-primitive.md` §2.1c, §5.5 and §5.7.
- **Status**: open

### [2026-10-08] ⚠️ URGENT Ops: find any AgentCore agent in our accounts that still runs on a default execution role (AgentCorruption)
- **Source**: Phil-initiated, from Zenity Labs' AgentCorruption disclosure (2026-10-08, SecTor). A prompt-injected agent used a web-request tool to read the instance metadata endpoint, returned its execution role's credentials, and used them from outside AWS. The **default** AgentCore execution role was account- and region-wide, so the credentials reached every agent in the account: `InvokeAgentRuntime`, `ListEvents` (other users' conversations), `CreateEvent` (planted memories), `GetResourceApiKey`, `secretsmanager:GetSecretValue`, and ECR pulls. AWS made new agents IMDSv2-only on 2026-02-14 and narrowed the default role on 2026-09-29. AWS calls it documented behavior, and there is no CVE.
- **Our exposure**: the attack as disclosed doesn't land on our platform. `fetch_url_content` refuses metadata, link-local and private targets, and as of this PR also checks the address it actually connected to. Our runtime uses its own CDK role, not the default one. The Code Interpreter and Browser sandboxes' roles can only write logs. **The real risk is a neighbour.** Any agent, runtime, Code Interpreter or Browser created by hand (console, starter toolkit, a spike or an experiment) in the same account and region may still carry the old default role, and our resources have no resource policies to keep it out.
- **Surface**: ops only.
  - (1) In the dev and prod accounts, list every AgentCore runtime, Code Interpreter and Browser in each region we use, and the role behind each. Treat any `AmazonBedrockAgentCoreSDKRuntime-*` or console-created role as suspect. Delete the resource, or give it a least-privilege role.
  - (2) Confirm our own Runtime is on IMDSv2-only. `backend.yml` updates it on every deploy, so it should be, but confirm it.
  - (3) Search CloudTrail since 2025-12 for the runtime, app-api, scheduled-runs and KB-sync role sessions being used from outside AWS (source IP or user agent), focusing on `GetResourceOauth2Token`, `GetWorkloadAccessTokenForUserId`, `GetSecretValue`, `ListEvents` and `CreateEvent`.
- **Effort × Impact**: S × H
- **Subtracts**: yes, if (1) finds leftovers to delete.
- **Status**: parts 1 and 2 done 2026-10-22, read-only; part 3 (CloudTrail) and the dev cleanup are open.
  - **Production**: 2 runtimes, 1 Code Interpreter, 1 Browser in us-west-2, none in us-east-1. All on this deployment's own roles, no default-role agents, no `AmazonBedrockAgentCore*` roles in the account. IMDSv2 required on both runtimes. One runtime (`entra_id` variant) was last updated 2026-04-15 and looks like a pre-V2 leftover on the shared role; confirm nothing uses it, then delete it.
  - **Development**: 6 runtimes, 3 Code Interpreters, 3 Browsers, all runtimes IMDSv2. Besides this deployment's own, 4 legacy `strands_agent_chatbot_*` runtimes plus a legacy Browser and Code Interpreter, public and READY, last updated April. One legacy role grants `bedrock-agentcore:*` on the whole account (shared by a legacy Browser) and another grants the OAuth-token and workload-identity actions on `*`: the AgentCorruption shape, though the roles last ran 2026-04-24. Also 4 orphan `AmazonBedrockAgentCoreRuntimeDefaultServiceRole-*` roles with narrow policies, attached to nothing. Recommend deleting all of it.
  - **Open**: (3) CloudTrail, where `lookup-events` reaches back 90 days only, so an older window needs a trail in S3 or Athena. The inventory script is a ten-line `boto3` loop over `list_agent_runtimes`, `list_code_interpreters`, `list_browsers` and `get_*`, since the installed AWS CLI predates the AgentCore commands

### [2026-10-08] Security: scope the runtime, app-api and worker IAM roles to this deployment's own AgentCore resources
- **Source**: Phil-initiated, AgentCorruption follow-up (see the entry above). Our roles are custom, but several statements are as broad as the default role was. Whoever holds the credentials of any of these roles reaches every AgentCore deployment in the account and region, not just ours.
- **Surface**: infrastructure. `constructs/inference-api/inference-api-iam-roles.ts`, `constructs/app-api/app-api-iam-grants.ts`, `scheduled-runs/scheduled-runs-construct.ts`, `kb-sync/kb-sync-construct.ts`, and the Code Interpreter, Browser and Gateway constructs.
  - Drop the runtime's `AgentCoreMemoryAccess` statement on `memory/*`. The Runtime construct already grants the same actions on our own memory.
  - Narrow the vault grants (`token-vault/*`, `workload-identity-directory/*`) to `token-vault/default` and the `platform-workload` identity, in all four roles.
  - Narrow `gateway/*`, `code-interpreter-custom/*` and `browser-custom/*` to this stack's ARNs. app-api's gateway-target CRUD on `gateway/*` would let a stolen credential add an MCP target to any gateway in the region.
  - Tighten the runtime trust policy's `aws:SourceArn` from `…:*` to our runtime. Add `SourceAccount` and `SourceArn` conditions to the Code Interpreter, Browser and Gateway trust policies, which have none.
  - Review `aws-marketplace:Subscribe` on `*`.
- **Known limit**: IAM can't scope `GetWorkloadAccessTokenForUserId` by user. The runtime mints tokens for every user by design, so its credentials always mean every user's vaulted OAuth tokens. That is why keeping metadata out of every tool's reach matters most.
- **Effort × Impact**: M × H
- **Subtracts**: yes. A redundant account-wide statement and several wildcards.
- **Risk**: a trust-policy change rolls the Runtime. A too-narrow ARN fails at call time, so deploy to dev and run the smoke matrix plus an OAuth MCP tool, scheduled runs and KB sync before prod. IAM statements are not CloudFormation resources, so the stack's resource budget is unaffected.
- **Status**: open.

### [2026-10-08] Security: decide the Code Interpreter's network mode, and gate the Office tools' generated code
- **Source**: Phil-initiated, AgentCorruption follow-up. The custom Code Interpreter runs in `PUBLIC` network mode (`constructs/agentcore/code-interpreter-construct.ts`). `python_ast_policy.py` used to say it had no outbound network; this PR corrects that. The diagram and spreadsheet tools run model-written code through the AST allowlist (`validate_diagram_code`). The Word, PowerPoint and Excel tools wrap `python_code` in a template and run it with no check, so a prompt-injected document can send the session's files to another host.
- **Surface**: infrastructure + backend (`builtin_tools/word_document_tool.py`, `powerpoint_presentation_tool.py`, `excel_spreadsheet_tool.py`)
- **Options**: (a) `SANDBOX` network mode, if none of the tools needs internet (to be checked: package installs, remote fonts, image fetches). (b) Run the Office tools' code through an AST policy too. (c) Both.
- **Effort × Impact**: M × M
- **Subtracts**: no.
- **Status**: open.

### [2026-10-08] Security: close browse_web's remaining paths to internal addresses
- **Source**: Phil-initiated, AgentCorruption follow-up. This PR makes `_validate_url` refuse loopback, link-local, private and metadata IP literals in every spelling Chromium accepts (decimal, hex, octal, IPv4-mapped). Two gaps remain. (1) A hostname whose DNS answer is internal: the browser resolves DNS in AWS's network, so our runtime can't check it. (2) A page or a `script` action that navigates by itself never goes through `_validate_url`. The session URL policy can't close either, because AgentCore accepts only `RECOMMENDED` at session level, and `CDK_BROWSER_URL_BLOCKLIST` defaults to empty.
- **Exposure today**: low. The Browser's role can only write logs, so even a reachable metadata endpoint yields almost nothing.
- **Surface**: infrastructure (`config.ts` browser blocklist default, `browser-policy-construct.ts`) + backend (`browser/session_pool.py`)
- **Options**: ship a default `URLBlocklist` baseline (`169.254.169.254`, `169.254.170.2`, `[fd00:ec2::254]`, `metadata.google.internal`, `localhost`) that per-environment lists add to. Move to a `MANAGED` policy on the custom Browser resource if AgentCore supports it there; `request_user_login` is already waiting on that.
- **Effort × Impact**: S × M
- **Subtracts**: no.
- **Status**: open.

### [2026-10-08] Security: review Memory Spaces as a persistent prompt-injection channel
- **Source**: Phil-initiated, AgentCorruption follow-up. The disclosure's persistence step planted memories that steered every later conversation. Our version is Memory Spaces. `memory_write` lets the model replace `MEMORY.md`, and project tools add `memory_save` and `memory_propose`. `MEMORY.md` and every `alwaysLoad` entry are put into the prompt each session (`apis/shared/memory/hydration.py`, up to ~6k tokens), including for other members of a shared project. One injected page or document in one turn can therefore persist instructions into every later session of that space. Space scoping limits it to the user or the project, but it never expires on its own. AgentCore LTM has no direct write tool. Its records come from the service's extraction of conversation turns, which an injected turn can still steer.
- **Surface**: backend (`builtin_tools/memory_spaces/`, `apis/shared/memory/hydration.py`) + frontend (memory review UI)
- **Options**: write-time screening for instruction-shaped content. An "added by the agent while reading external content" provenance mark that the hydration framing exposes to the model. Require `memory_propose` (human-accepted) instead of `memory_save` in shared projects. A visible diff or notification when the agent edits `MEMORY.md`.
- **Effort × Impact**: M × M
- **Subtracts**: no.
- **Status**: open.

### [2026-10-07] ⚠️ URGENT Chore: run the conversation-archive backfill on production as soon as #1450 is there, before the cliff prune
- **Source**: Phil-initiated, from #1475 (conversation search PR-3) and the q1 answer below. Raising Memory's `eventExpiryDuration` to 365 days (#1450) does **not** extend events already written, so every prod session written before #1450's prod deploy still loses its messages at 90 days, and keeps doing so for 90 days after that deploy. Copying a session's still-live events into the conversation archive is the only way to keep them. Each day of delay loses the sessions that cross 90 days that day; sessions already past it cannot be recovered.
- **Surface**: ops only. `backend/scripts/backfill_conversation_archive.py` (dry-run default, `--out`, `--user`, `--limit`, `--sleep`, `--apply --confirm-prefix`). It copies every live session's Memory history into `{prefix}-conversation-archive`, oldest first, never overwriting a key that exists. Prod has `CONVERSATION_INDEX_ENABLED` off, so the apply needs **`--archive-without-index`**: archive only, nothing indexed. Those objects are not indexed later by themselves either, if prod ever turns search on. The script runs from a local checkout and reads app-api's environment from the task definition, so the run itself needs no deploy. What users see does: `GET /sessions/{id}/messages` reads the archive only once #1475 is in prod. Until then a rescued session whose events expire still opens empty, but its turns are kept.
- **Effort × Impact**: S × L. It is the only rescue for every pre-#1450 prod conversation still inside its 90 days.
- **Subtracts**: no. It adds a second copy of transcripts, which the archive's retention lifecycle bounds.
- **Dev run (2026-10-07)**, three passes. Dry run: 1,135 live sessions, 1,091 with turns, 2,142 turns, 4 already archived, 2,138 to write (~2.5 MB), oldest turn 2026-07-10, which is about 89 days old, so it was one to two days from expiry. `--apply --user` for two owners: 34 and 930 written, and a re-run found 0 to write. Then everyone, in 14 minutes at the default pacing: 1,174 written (~1.5 MB), 968 already present, 0 raced, 0 failed puts. Afterwards the bucket held exactly 2,142 objects across 1,091 sessions, which matches the plan. No `<user_context>` appeared in the objects. Indexing was not fully clean: 18 ingests in four consumer batches (19:04–19:05 UTC) failed with `duplicate documents in the request`. The KB document id `conv#{session}#{index}` does not include the user, and dev has security-probe sessions that reuse one session id under two users. So two users' turns collide on one document: they fail together in a batch, or the later one replaces the other. The archive writes are unaffected. Prod's run is archive-only, so it is unaffected too, but the id needs fixing before prod turns the index on. Phil has been told. One read fails on every run: a leftover probe row whose session id (`bad id'--`) Memory rejects. It makes the script exit 1, and a follow-up PR holds such ids instead (`invalid_memory_session_id`).
- **How to run it**: (1) Run this **before** the cliff prune's second run. The prune never deletes a session with archive objects, so the order only matters for sessions this rescues. (2) Dry-run with `--out` and read the report: `failedSessions` should be about 0, and `oldestCreatedAt` should be just under 90 days old. (3) `--apply --confirm-prefix boisestateai-v2 --archive-without-index --user <one owner>`, then confirm a re-run of that owner reports `toWrite: 0`. (4) The whole fleet with the same flags. With the index off, the 0.2 s default pacing (which exists for the downstream ingest) can drop to `--sleep 0.05`. Memory reads are the remaining load. (5) Re-run once right after #1450 deploys, to catch turns written since the first pass on the old 90-day clock. Optionally, if the release slips, run a pass before #1450 deploys too, because every day of waiting loses sessions. (6) Record the counts here (no ids) and close the entry.
- **Continuing a rescued conversation**: #1478 serves archive-only conversations read-only, with a *Start a new conversation* button, so a new turn can't overwrite archived turn 0 (spec §10 q4). It needs to be in prod before rescued sessions' events expire there.
- **Status**: first pass done in production on 2026-10-09 — the archive holds 64,072 objects written that day and 14,680 sessions in total (read-only listing 2026-10-22). #1450, #1475 and #1471 shipped in 1.27.0. **Unconfirmed:** the step-5 re-run after #1450 deployed; a dry run says (`toWrite`). Production's conversation index has been on since 2026-10-09, so `--archive-without-index` should not apply. Phil runs every `--apply`
- **Status 2026-12-25 (review)**: **last chance is 2027-01-06.** 1.27.0's prod `platform.yml` run finished 2026-10-09 03:51 UTC, so the last events on the old 90-day clock expire by about 2027-01-07 03:51 UTC. A dry run reporting `toWrite: 0` closes this entry. reviews/2026-12-25.md ▸ #1.

### [2026-10-07] Chore: prune the sessions past the 90-day cliff in production (twice), then arm the daily pruner — after #1450 and #1471 reach `main`
- **Source**: Phil-initiated, from #1471 (conversation search PR-2c). Before #1450 raised Memory's event expiry from 90 to 365 days, 1,439 of 13,057 active prod sessions (2026-10-06) had already lost their messages and open as "No messages yet". The daily retention pruner only takes sessions past 365 days, so it will not reach them for months. Phil chose a one-off script over a permanent pruner criterion.
- **Surface**: ops only. `backend/scripts/prune_sessions_without_events.py` (dry-run default, `--out`, `--user`, `--limit`, `--sleep`). It deletes sessions older than 90 days whose Memory events **and** archived turns are both gone, through `SessionDeleteCascade`. It stops if none of the five newest sessions shows Memory events. Then set `CDK_CONVERSATION_RETENTION_PRUNE_ARMED=true` in the `production` GitHub environment.
- **Effort × Impact**: S × M
- **Subtracts**: yes. It removes ~1.4k empty conversations from users' sidebars and their orphaned summary records.
- **q1 is answered (measured on dev, 2026-10-07): raising `eventExpiryDuration` does NOT extend events already written.** All 35 dev sessions whose last turn was 90.09–93.86 days old had zero events; the one at exactly 90.00 days still had its 23. So prod sessions keep falling off the cliff on the old clock until 90 days after #1450's prod deploy, and **the second run in step (5) is required, not conditional.** PR-3's backfill is the only rescue for the sessions still alive. Dev rehearsal on 2026-10-07: `--user` + `--limit 3`, then everything: 100 deleted through the cascade, 0 failures, the one session with a pending interrupt kept; dev's cliff grows by a few sessions a day until ~2027-01-04.
- **How to run it**: (1) Once #1450 is in prod, dry-run with `--out` and read the report: the count should be the 1,439 order and growing daily, and `held.has_events` should be small. (2) `--apply --user <one owner>`, then confirm in the app that their empty sessions are gone and nothing else is. (3) `--apply` in batches of 500. (4) Put the second run on the calendar for the #1450 prod deploy + 90 days, when the cliff stops growing. (5) Run PR-3's backfill on prod as early as possible, so sessions still inside the 90 days are archived before their events expire; the script never deletes an archived session. (6) Separately, read a few daily pruner dry-run reports from prod logs (app-api log group, `conversation retention prune:`; the SSM record is `/{prefix}/conversation-retention/prune-dry-run`). If they look right, set `CDK_CONVERSATION_RETENTION_PRUNE_ARMED=true` in prod.
- **Status**: open. The daily pruner's schedule is enabled in production but `CONVERSATION_RETENTION_PRUNE_ARMED=false`, so it deletes nothing (2026-10-22). Whether the one-off script has run is unconfirmed. Unblocked since 1.27.0; Phil runs the `--apply` steps
- **Status 2026-12-25 (review)**: the second run (step 4) falls due on or after 2027-01-07, once the last 90-day events expire. Run the archive dry run above first.

### [2026-10-30] Standing: promote flags that are on in prod but off by default, once per release cycle
- **Source**: Phil-initiated, at the 1.32.0 cut, when rewind and fork went on in prod with the default left off: *"I'm worried I'll forget and then a fresh install won't have all the features."* Tracked in #1798, which has the per-flag checklist and each flag's promotion condition; tick it off there. The sibling of the rollout-switch review below: that one retires switches nobody flips, this one promotes features we run and never ship on.
- **Surface**: `apis/shared/feature_flags.py` (the reader's `== "true"` becomes `!= "false"`), `infrastructure/lib/config.ts` (default `true`), all three `environment*.ts`, the docs-site flag reference (default and **Kind**), CHANGELOG **Changed**, release notes **Default changes**
- **Effort × Impact**: S per flag × H. A fresh deployment gets only what defaults on; every release a flag stays opt-in is a release the public stack lacks a finished feature.
- **Subtracts**: no. It adds a default, and usually nothing else changes.
- **How to run it**: `node scripts/release/check-new-feature-flags.mjs` lists the SPA half (`true` in `environment.production.ts`, `false` in `environment.ts`); #1798 adds the backend-only flags the script cannot see. For each, check the condition: shipped in a `main` release, on in prod at least two weeks with no flip and no incident traced to it, and the readout it was waiting on (if any) recorded. Recommend **Ship** for each one that passes, as its own PR into `develop`. Recommend **Defer** with the reason for the rest. A flag that is deliberately opt-in because it costs money or retains data (`ATTACHMENT_KB_ENABLED`, `CONVERSATION_INDEX_ENABLED`) is a decision to revisit, not a promotion to recommend by default.
- **Status**: open, recurring. **First pass (any review after 1.32.0 reaches prod):**
  - **Eligible two weeks after 1.32.0 reaches prod**: `SESSION_REWIND_ENABLED` / `features.sessionRewind`, `SESSION_FORK_ENABLED` / `features.sessionFork`.
  - **Gated on something else**: `SESSION_PREWARM_ENABLED` / `features.sessionPrewarm` (the Runtime V2 readout of what turnless warms cost, `docs/specs/agentcore-runtime-v2.md` §5a).
  - **Deliberately opt-in, revisit**: `ATTACHMENT_KB_ENABLED` / `features.attachmentKb` ($5/GB-month), `CONVERSATION_INDEX_ENABLED` (retention).

### [2026-10-03] Standing: rollout-switch retirement review, once per release cycle
- **Source**: Phil-initiated. Tracked in #1422, which has the per-switch checklist; tick it off there. The retirement rule is in #1420 (`CLAUDE.MD`, Feature Flags, *Feature switches stay; rollout switches retire*). We had added about six default-on switches per release and never retired one.
- **Surface**: backend (`apis/shared/feature_flags.py` and each switch's call sites), the docs-site flag reference's **Kind** column, CHANGELOG
- **Effort × Impact**: S per switch × M
- **Subtracts**: yes, by construction. Each retirement deletes a reader, an off path and its tests from code that is mostly on the turn path.
- **How to run it**: read the Kind column. For each *Rollout* row, check its condition: it shipped in a `main` release, has run at least two weeks in prod since then, the switch is unset in prod and dev (an out-of-band `=false` on the Runtime counts as a flip), and its readout is recorded. Cross-check against #1422's checklist. Recommend **Ship** for each one that passes, batched into a single cleanup PR with one CHANGELOG `Removed` entry per variable. Recommend **Defer** with the reason for the rest. A switch someone has turned off is a bug to fix, not a reason to keep the switch. Never remove a *Feature* row this way.
- **Status**: open, recurring. **First pass (any review after #1420 merges):**
  - **Eligible now** (shipped in 1.24.0 or earlier): `AGENT_STATUS_LIVE_DRAIN_ENABLED`, `AGENT_PREPARING_PHASE_ENABLED`, `ATTACHMENT_TURN_GUARD_ENABLED`, `CONFIG_CACHE_ENABLED`. ⚠️ Confirm none of them is set in prod's task definition or Runtime environment before recommending Ship.
  - **Eligible two weeks after the next release reaches prod**: `MCP_PARALLEL_PREFLIGHT_ENABLED`, `KB_SEARCH_AHEAD_ENABLED`, `MEMORY_RETRIEVAL_PREFETCH_ENABLED`, `HISTORY_COUNT_PREFETCH_ENABLED`, `INLINE_ATTACHMENT_PERSIST_ENABLED`.
  - **Gated on something else**: `AGENT_BUILD_SHARED_SESSION_ENABLED` (Runtime V2 plus a clean snapshot restore, see the V2 entries below), `COMPACTION_SUMMARY_EXTRACT_ENABLED` (prod quality readout), `DOCUMENT_OFFLOAD_ENABLED` / `_REHYDRATE_` / `_DIGEST_` (the quality check waived in `docs/specs/document-offload-evaluation.md`, see [2026-09-21] *The cheap quality veto does not exist*).
- **Status 2026-10-16 (review)**: no pass yet. All four eligible readers are still in `feature_flags.py` (:439, :471, :554, :644). 1.28.0 (#1628) is the third release since #1420 without the cleanup. reviews/2026-10-16.md ▸ #6.
- **Status 2026-11-03 (review)**: no pass yet. All four eligible readers are still in `feature_flags.py` (:494, :527, :600, :716). No retirement in 1.28.0 → 1.32.0. reviews/2026-11-03.md ▸ #1 asks for Ship or an explicit decline of the rule; no further defer.
- **Status 2026-11-20 (review)**: **first pass shipped** in `ec3be085e` (#2081, 2026-11-14): the four eligible switches retired, readers, off paths and tests deleted, CHANGELOG `Removed` entries written. Next eligible: the five 1.2x-era switches in the second bullet, once their two prod weeks are confirmed. reviews/2026-11-20.md.

### [2026-09-30] Backend test suite: shard across runners (#1390) and fix fixture scope (#1391)
- **Source**: Phil-initiated. The PR gate ran every suite on every pull request: a two-file docs PR paid the same 7–8 minutes as a backend change, and the backend pytest job alone was 7:02 with every other job under 2 minutes. Two things landed together in the path-filter PR: the `changes` job in `ci.yml` now runs only the suites a PR's paths can reach (`scripts/ci/classify-changes.sh`, fail-open, pinned by `test_ci_path_filter.py`), and the backend job runs `-n logical` — `-n auto` counts physical cores when psutil is installed, so the 4-vCPU runner started 2 workers.
  - **What the profile showed.** Of the time measured across the suite (every phase ≥50 ms), fixture setup was 1,846 s against 399 s of test body. 77 files enter `mock_aws()` and create tables per test function; 5 files use any broader scope. One file alone: 21.8 s setup, 0.9 s test code. The top 25 files are ~950 s of ~2,245 s and are listed in #1391.
  - **Two follow-ups, complementary.** #1390 shards the backend job across 3 runners with `pytest-split` (new dev dep, needs approval) — a CI-only win, floor ~2–2.5 min. #1391 scopes the moto fixtures at module level file by file — the bigger lever, and the only one that speeds up local runs.
- **Surface**: CI only for #1390; test files only for #1391. No production code.
- **Effort × Impact**: #1390 M × M (one workflow change plus a durations file with an owner). #1391 M × H, incremental (one PR per handful of files; track the setup:call ratio).
- **Subtracts**: no. Both reduce PR wall clock without dropping a test.
- **Status**: open; issues carry the acceptance criteria. Also worth a decision: `develop` has no required status checks, so the PR gate is advisory today. The job-level filter shape was chosen so that adding them later does not strand a skipped suite as "Expected".

### [2026-09-25] Track harness-sdk#4618 — upstream will make Bedrock `inputTokens` inclusive of cache tokens, the opposite of what our cost math assumes
- **Source**: Phil-initiated. Tracks https://github.com/strands-agents/harness-sdk/issues/4618 (opened 2026-09-25 by a maintainer, labels `area-model` / `area-otel`). It is the declared successor to [#3546](https://github.com/strands-agents/harness-sdk/issues/3546), which will close when [#4617](https://github.com/strands-agents/harness-sdk/pull/4617) (TS only) merges.
- **What #4618 proposes**: one canonical `Usage` convention, semconv **subset**. `inputTokens` includes cache reads and writes, the cache fields become breakdowns of it, and `totalTokens == inputTokens + outputTokens`. It is enforced **in each provider adapter**, so Bedrock and Anthropic would fold cache tokens into `inputTokens`. The read-time guess (`_total_prompt_tokens`) is deleted, and a reasoning-token field is added as a subset of `outputTokens`. It covers both `strands-py` and `strands-ts`.
- **Why it matters here**: this stack uses the **disjoint** Converse convention everywhere:
  - `apis/shared/costs/calculator.py` (`calculate_message_cost` prices each bucket separately)
  - the context-size sum in `agents/main_agent/streaming/stream_coordinator.py`
  - `apis/shared/observability/prompt_cache.py` and `prefix_tokens.py`
  - the `C#` rows in `apis/shared/sessions/metadata.py`

  `usage_normalization.py` exists to force OpenAI-family usage *into* that shape, and it deliberately leaves Bedrock untouched. If #4618 ships and we bump, every cached Bedrock token is priced twice: once at the input rate, then again at the cache-read rate (or the 1.25× write rate). On our Haiku 4.5 default, with 30k–150k-token cached prefixes, that inflates cost and **quota** by several times on most turns. Nothing errors. Direct boto3 Converse callers (`app_api/chat/converse_routes.py`) would keep the disjoint shape, so our code would hold both conventions at once.
- **Surface**: backend. `apis/shared/models/usage_normalization.py` (Bedrock would need the same subtraction OpenAI gets; the "leaves Bedrock untouched" contract inverts), plus the consumers listed above, plus the `strands-agents` pin (`==1.55.0` in `backend/pyproject.toml`).
- **Effort × Impact**: L to watch. M × H when it lands, because a silent cost and quota inflation on the dominant path is the worst failure class this repo guards against.
- **Subtracts**: partly. The subset convention is the one semconv and OpenAI already use, so once *every* adapter emits it we could normalize **one** way for all providers (subset → disjoint in a single place) instead of branching by provider. The reasoning-token field could also feed per-call cost attribution for reasoning models. The price is a coordinated change at the pin bump.
- **Status**: open, **watch only**. As filed, the issue asks for a design doc first and has no PR. Two related items moved the same day: our [#4193](https://github.com/strands-agents/harness-sdk/pull/4193) (`cache_write_tokens` mapping) **merged 2026-09-25 at 21:25 UTC, after `python/v1.57.1` was cut**, so it ships in the next Python release. #3546 is closing via #4617.
- **Gate (added to `kaizen-research/SKILL.md` §2a)**: any Strands bump PR must check whether the Bedrock adapter folds cache tokens into `inputTokens`. The tell is `_total_prompt_tokens` disappearing. If it does, the bump **must** carry the matching `normalize_usage` change and a live before/after check that one cached Bedrock call prices identically. Our comment was posted 2026-09-25 (https://github.com/strands-agents/harness-sdk/issues/4618#issuecomment-5841509350). It asks for four things:
  1. a breaking-change callout for Bedrock and Anthropic in the release notes
  2. a guaranteed identity for every provider: `input - cacheRead - cacheWrite` equals the uncached input and is never negative
  3. how `BedrockModel` handles the model-family split (GPT over Converse already reports subset; Claude reports disjoint)
  4. confirmation that reasoning tokens are a subset of `outputTokens`

  Each run, check the thread for replies to these.
- **Done when**: #4618 either closes without changing Bedrock semantics, or its change is adopted here behind a verified pricing check and `usage_normalization.py` has been reduced to one convention.

### [2026-09-25] Finish the runtime log retention work: production orphans, the deploy-time race, and the development account's 10-year default
- **Source**: Phil-initiated, following #1332 (the daily `RuntimeLogRetentionSweepConstruct`), which was merged and dev-validated on 2026-09-25. Content-capture fixes (#1310, #1317) stop new conversation text from reaching the runtime's OTEL logs, but text logged before them is still stored. The audit behind #1332 counted groups and bytes only, never event content:
  - **Production**: 10 orphaned runtime log groups, about 1.5 GB, all with **no retention**. They last received events between February and June 2026. 2 share the current runtime name; 8 use older names. There are also 4 legacy vended groups (`/aws/vendedlogs/bedrock-agentcore/{identity,runtime}/…`) with no retention.
  - **Development account**: 272 orphans were at 3653 days. All are now at 30.
- **Surface**: ops (production one-off), plus infrastructure:
  - `lib/constructs/inference-api/inference-agentcore-construct.ts` (`RuntimeLogRetention`)
  - `.kiro/steering/observability.md` §9
- **Effort × Impact**: L × M. This is a privacy item before it is a cost item: the orphans hold prompt and reply text from before the content-capture fixes.
- **Subtracts**: yes. About 1.5 GB of never-expiring conversation logs in production, and one false claim in both code and docs.
- **Dev validation of #1332 (2026-09-25, after the automatic `platform.yml` deploy of the merge commit)**:
  - Deployed shape: `<prefix>-runtime-log-retention-sweep` (python3.13, arm64, `RETENTION_IN_DAYS=30`) and a `rate(1 day)` rule that is `ENABLED`.
  - The role's inline policy holds exactly two statements: `logs:DescribeLogGroups` on `log-group:*`, and `logs:PutRetentionPolicy` on `…/runtimes/<runtime-name>-*`. There is no delete action.
  - One orphan was set back to 3653 days to mimic the landing zone.
    - The dry-run invoke returned `matched=4 updated=1 failed=0` and changed nothing.
    - The real invoke returned the same counts, and all 4 groups ended at 30 days. The live group was never touched.
  - ⚠️ `iam simulate-principal-policy` is **not usable** for these ARNs. It returned `implicitDeny` even for `DescribeLogGroups`, which the real function had just called successfully. The deployed policy text is the evidence for the scope, not the simulator.
- **Status**: open. Four parts, independent of each other.
  1. **Production one-off. A human runs it; it does not wait for a release.** The commands are in the #1332 PR body under "Production: commands for an operator to run".
     - Record the groups with no retention into two files. Expect 10 runtime groups and 4 vended groups.
     - Set 30 days on them. Every command filters on `retentionInDays==null`, so it cannot reach the live group or any group that already has a policy.
     - Verify that both null counts are 0.
     - Deleting the emptied groups is optional and irreversible. It gains nothing for privacy, because the events expire either way.
     - Record the before and after counts here.
  2. **After #1332 reaches `main`: verify the sweep in production.** This is read-only for an agent.
     - Confirm the function `<prefix>-runtime-log-retention-sweep` and its daily rule exist.
     - After the first tick, its log shows `Retention sweep: matched=3 updated=… failed=0`. After part 1, `updated` should be 0. Before part 1, it should be 2.
     - `put-retention-policy` is IAM-scoped to `/aws/bedrock-agentcore/runtimes/<runtime-name>-*`. The 8 groups with older names are covered only by part 1.
  3. **Fixed in #1345, awaiting merge.** **Fix the "PutRetentionPolicy creates the group" claim. It is false.**
     - #1345 adds `ignoreErrorCodesMatching: 'ResourceNotFoundException'` to both calls and removes the unused `logs:CreateLogGroup` grant. It also corrects the comment and §9 and adds two jest assertions. The dev probe was re-run for it and returned the same `ResourceNotFoundException`.
     - Checked in dev on 2026-09-25: calling it on a missing group returns `ResourceNotFoundException` and creates nothing.
     - The claim appears in the comment above `RuntimeLogRetention` and in `observability.md` §9.
     - Deploys succeed today only because the Runtime's own role creates the group first. CloudTrail shows about a 25 s lead over the custom resource.
     - A Runtime whose first container start loses that race would fail the stack update.
     - Recommendation: add `ignoreErrorCodesMatching: 'ResourceNotFoundException'` to both calls, since the daily sweep catches the group within a day. Correct the comment and the doc. Add a jest assertion on the ignore pattern.
     - Rejected: adding a `CreateLogGroup` call first. It would race the Runtime's own create the other way round.
  4. **The development account's 10-year default is a governance question, not a code change.** That account's landing zone sets 3653 days on every `CreateLogGroup` event, about 10 minutes after it happens. That has three consequences:
     - (a) CDK-managed log groups drift to 3653 there. The memory vended group was confirmed.
     - (b) `aws/spans` is at 3653. It is account-wide and still carries MCP tool-call arguments and results; see the MCP-span channel, #1326.
     - (c) 5 groups belonging to other experiments' still-existing runtimes are at 3653.
     - Ask the cloud team whether 3653 days is policy. If it is, set `CDK_OBSERVABILITY_RUNTIME_LOG_RETENTION_SWEEP_ENABLED=false` in the `development` GitHub environment. If it isn't, ask them to exempt this stack's prefix, and set `aws/spans` retention once by hand.
     - None of this applies to production, which has no landing zone and where `aws/spans` is at 30 days.
- **Done when**:
  - Part 1: the production null counts are 0.
  - Part 2: a production sweep log line shows `failed=0`.
  - Part 3: merged.
  - Part 4: answered, and the development environment's flag is set to match.

### [2026-09-25] Chore: clear the rows deleted agents left in production — after #1293 and #1301 reach `main`
- **Source**: Phil-initiated, from the Shared Projects dev-validation follow-ups (PRs #1293, #1301). A read-only scan of production on 2026-09-25 found 22 `AST#` partitions with no `METADATA` row (agents deleted through `DELETE /agents/{id}`, which until #1301 deleted only the record): 522 `DOC#` rows (507 `complete`, about 30 MB of source objects still in S3 and still in the legacy vector index), 38 `SHARE#` rows (37 on one agent) and 2 `CRAWL#` rows. No orphaned `KB#` records and no orphaned sync policies, so nothing is billing in Bedrock.
- **Surface**: ops only — `backend/scripts/cleanup_orphaned_agent_rows.py` (#1301). No code change.
- **Effort × Impact**: L × L–M
- **Subtracts**: yes — 522 dead document rows, their S3 objects and vector chunks, and 38 share rows that every affected recipient's "Shared with me" query reads and discards.
- **Status**: blocked on release. ⛔ **Do not run before #1293 and #1301 are on `main` and deployed to production.** Until then, deleting from the Agents page keeps creating new orphans and would leak a managed KB. Run it from a checkout that includes #1301, because the script imports the fixed vector probe (`GET_VECTORS_MAX_KEYS`). A human runs this; production is read-only from agents.
  1. Take an on-demand backup of the production `boisestateai-v2-rag-assistants` table. It has PITR, but take the backup anyway.
  2. Report only: `AWS_PROFILE=<prod profile> backend/.venv/bin/python backend/scripts/cleanup_orphaned_agent_rows.py --project-prefix boisestateai-v2 --region us-west-2 --out orphan-report.json`. Expect about 22 orphans. Compare against the counts above; a large difference means something else changed, so stop and look.
  3. Apply to one agent: `... --apply --confirm-prefix boisestateai-v2 --agent <an id from the report>`. Check that its partition is empty, nothing is left under `assistants/<id>/` in the documents bucket, and a document's vector key (`<documentId>#0`) no longer resolves.
  4. Apply to the rest: `... --apply --confirm-prefix boisestateai-v2 --out orphan-apply.json`. Every document should report `deleted`; a `kept` document failed a cleanup phase, and re-running is safe.
  5. Re-run the report. Expect 0 orphans, apart from any agent deleted in the last 24 hours, which the age guard skips.
- **Done when**: the report shows 0 orphans. Record the before and after counts here and close the entry.
- **Status 2026-12-25 (review)**: kept open. reviews/2026-12-18.md listed it with the "verify-only" chores, but it isn't one: about 30 MB of deleted agents' source documents may still be in S3 until a person runs the script.

### [2026-09-25] A/B the V2 AgentCore Runtime in dev
- **Source**: research/2026-09-25.md ▸ Top 5 #1 — https://aws.amazon.com/about-aws/whats-new/2026/09/new-agentcore-runtime-generally-available (GA 2026-09-18). Relates to [2026-09-04] W5 part (2).
- **Surface**: infrastructure — `lib/constructs/inference-api/inference-agentcore-construct.ts:297` (`CfnRuntime`, no `platformVersion` today), `infrastructure/test/`
- **Effort × Impact**: L–M × H
- **Subtracts**: likely — the W5 instance-based-SKU arithmetic changes basis if V2 bills used rather than peak memory; possibly cold-start mitigations.
- **Unlocks**:
  - Pay-for-used Runtime memory — the first lever on the 73%-of-AICC line that is neither a token change nor a session-lifetime change.
  - P75 cold start ~1.9–2.0 s (vs 5.4–30 s on V1) — first-turn TTFT.
- **Status**: open. The plan and pre-work findings are in **`docs/specs/agentcore-runtime-v2.md`**.
  - ✅ **Gate 1 answered (2026-09-27).** The CFN schema has `PlatformVersion`, and it is **not** create-only, so flipping it is an in-place update and the runtime ID stays stable. The dev runtime reports `V1` today.
  - ⚠️ **Blocker B1.** `scripts/build/deploy-runtime-image-if-changed.sh` rebuilds a full-replacement `update-agent-runtime` payload from an allow-list that omits `platformVersion`. Every `backend.yml` deploy could therefore revert the runtime to V1. Fix it before the flag goes on.
  - ⚠️ **Gate 2 reframed.** V2 restores a snapshot of the running environment. The risk is less a contract change than import-time state cloned into every session. The concrete case is `runtime_health.py`, which stamps its idle clock at import (B2).
  - ⚠️ **The turn-latency EMF (#1184) can't see a Runtime cold start**, because it starts at handler entry. Measure cold starts from the client side (`tests/load`) (B3).
- **Status 2026-10-02**: plan merged as `docs/specs/agentcore-runtime-v2.md` (#1376, 2026-09-28). **Re-based by the [2026-10-02] entry above** on the published V2 price (memory 1.79× V1 → wins only below ~56% of V1 GB-hours) and on `aws-cdk-lib` 2.272.0's typed `platformVersion`. B1 still unstarted. Second week as the review's #1 (reviews/2026-10-02.md ▸ #1).
- **Status 2026-10-09**: B1 (#1512), the per-environment version (#1514) and the idle-clock fix (#1515) shipped in 1.27.0. **The first dev V2 flip failed** on a 2,560-byte environment-payload limit (spec §3 B4) and wedged the stack until a manual recovery. Plan re-sequenced (spec §7–§8): PR A derives the `{prefix}-{suffix}` names in `apis.shared.config` at process start (no read-site churn), adds a synth-time payload guard that refuses V2 over the limit, and a CDK test pinning the manifest to the template; PR B drops the 26 variables from the Runtime; then the dev A/B. 1.27.0's notes offer V2 without this warning and stay as published (no amendments); the docs-site and the next release's notes carry it.
- **Status 2026-10-16**: PR A (#1533) and PR B (#1535) merged. **Dev has been on V2 since 2026-10-10 19:10Z.** Warm-up moved before readiness (#1542), session prewarm (#1543) is on in dev, and B1's real test passed on a live image roll. GB-hours readout (spec §9, about 6 days on dev): V2 used 21.3 GB-hours/day against V1's 21.4 (0.99×) while carrying 1.6–2.5× the traffic. Runtime spend went from $0.22 to $0.44/day (+$0.22/day). Normalised, V2 used 0.40 of V1's GB-hours per session, 0.63 per non-warm invocation and 0.36 per vCPU-hour, but vCPU per invocation rose. Confounders: 205 prewarm invocations, and test bursts in both windows (the V2 flip evening is a quarter of V2's memory; 10-09 is 38% of V1's). **Prod call: need more data, leaning no-go on cost.** Make the prod decision as a latency purchase with the premium stated. Next: join warms to sessions, run a second V2 week (10-17 → 10-23), explain the vCPU rise, and take a prod V1 per-session baseline.
- **Status 2026-10-19 (queue cleanup)**: absorbs the last open piece of the resolved [2026-10-02] re-base entry. CDK's typed `CfnRuntime.platformVersion` needs `aws-cdk-lib` ≥ 2.272.0 (still `2.265.0`), and until then the untyped override at `inference-agentcore-construct.ts:454` stays.

### [2026-09-25] Curate Claude Opus 5.5 — and measure GPT-6 Luna as a side-channel candidate
- **Source**: research/2026-09-25.md ▸ Top 5 #5 — https://aws.amazon.com/blogs/machine-learning/claude-opus-5-5-is-now-available-on-aws/ ; https://aws.amazon.com/about-aws/whats-new/2026/09/openai-gpt-6-sol-luna-on-amazon-bedrock/
- **Surface**: frontend + backend — `admin/manage-models/models/curated-models.ts`; effort/thinking param handling; (Luna A/B only) `tool_summaries/summarizer.py`.
- **Effort × Impact**: L × M
- **Subtracts**: no — addition, justified: warm conversations are mostly cache reads, and Opus 5.5 reads are $0.20/MTok per Anthropic vs Opus 5's $0.50.
- **Unlocks**:
  - A cheaper top-tier Claude.
  - Possibly a Nova Micro successor for titles/summaries (measure, don't swap).
- **Status**: open. ⚠️ Rates from the AWS **model card** only; `us.*` id in dev (SCP denies `global.*`); thinking cannot be disabled — check against the effort selector (an effort switch already busts the cache); bracket the real cache minimum before any caching A/B.
- **Status 2026-10-02**: (a) **SHIPPED** — #1358 (`f3c90799`, 2026-09-27); prod rows added 2026-09-26 with the retirement redirect verified on one retired-model agent. Opus 5.5 cache read is 0.05× input on the Price List API, not the 0.1× default. (b) Luna side-channel A/B **deferred to 2026-10-23** (reviews/2026-09-25.md ▸ #6); fold with issue #1340 (admin-selectable summarizer model) when due.

### [2026-09-21] Sweep session anatomies at fleet scale — one session already refuted a queued decision, and 1.23.0 may have moved the write:read ratio
- **Source**: Phil-initiated, from a single prod session anatomy (`7f5f207f`, $21.84 / 48 Opus 5 calls, 2026-09-16→21). One session produced two results that no aggregate on the dashboard surfaces today, which is the argument for doing this at scale rather than one link at a time.
- **Result 1 — a free A/B across the Release 1.23.0 prod deploy (2026-09-20).** The session spans it, same user, same model, same conversation:

  | | calls | write:read | cacheWrite share of cost | TTL-expiry misses |
  |---|---|---|---|---|
  | 1.22.0 (rows 1-45) | 45 | **1:1.18** | 65% | 13 |
  | 1.23.0 (rows 46-48) | 3 | **1:18.3** | 13% | 0 |

  Both defects visible in the old half are ones 1.23.0 fixed: 7 `systemPromptHash` flips (only 2 explained by the Pacific date — the rest track *agent rebuilds*, which is the signature of the pre-`9f246cb7` hourly tick) and a prefix that reached **202,512 tokens with no cut** before model-relative compaction (`bc61808d`) shipped. If 1:18.3 holds up it is the first healthy ratio this platform has measured — July fleet-wide was 1:1.6-1:2 (`project_prod_cache_write_premium`). ⚠️ **It is 3 calls**, and one of them hit after a 4.08h gap that a 5-minute TTL cannot explain (a concurrent session almost certainly kept the shared tools+system prefix warm). **This number needs a real sample before anyone quotes it.**
- **Result 2 — it refuted the queued PR-5 decision** (the 1h static-prefix TTL item below), which was one flag flip and a dev week away from being run. Modelled net on this session: **-$0.78**, and *more* negative as the tool prefix grows (-$2.41 at a 166k static prefix). See that item's updated status for the break-even rule.
- **What to actually sweep** (all of it is already on the `C#` rows — content-free, no new instrumentation):
  1. **write:read per session, split on release / image tag.** Did 1.23.0 move the fleet ratio, or was `7f5f207f` lucky? This is the headline question.
  2. **The TTL-miss share of cache-writing calls per session.** Also the input to the PR-5 break-even rule — it decides that item without flipping anything.
  3. **The gap distribution on `miss_ttl_expired`.** On this session five of thirteen sat in the **5-9 minute** band — a user reading a long answer and replying just past the 5-minute TTL. If that band is fat fleet-wide it is a product-shaped cost fact (and the lever is reducing *what* gets re-written, not extending the TTL).
  4. **`cacheStatus` mix by model.** This session was Opus 5 at $5/$25 with 268k output tokens (31% of spend, avg 5,590/call, peaks near 18k). Worth knowing how much of prod spend rides the expensive models and whether those sessions differ structurally or only in unit price.
  5. **`agentSwitched` rows.** One here was `uncached` — 41,656 input tokens, **0 output**, 41s, $0.21 — and cached nothing, forcing the next turn into an 80,012-token `first_write`. That does not match the documented `@`-mention pattern (`miss_avoidable` with a real write, `project_agent_mention_prompt_cache`). Either an aborted call that still billed, or a second mention cost mode nobody has named.
- **⚠️ Carry the effective `maxInputTokens` per model into item 4.** A cohort comparison across models is confounded if their windows are wrong, because `maxInputTokens` drives *when* model-relative compaction fires (`window * COMPACTION_CEILING_RATIO`) — a model with a stale window compacts early and its whole cache profile shifts with it. Measured 2026-09-21: Sonnet 4.6 and Opus 4.7 carried 200,000 in the catalog against 1M on their model cards, and dev additionally had Sonnet 5 at 200,000. **Prod is clean** — Sonnet 4.6 is `enabled=False` there and Opus 5 / Sonnet 5 are correct — so this sweep's prod numbers are not contaminated; record the window alongside the ratio anyway, so the next sweep can tell the two causes apart. See #267 and the resolver in `apis/shared/models/context_window.py`.
- **Surface**: `apis/app_api/admin/costs/service.py` (`get_session_cost_anatomy`, `get_top_sessions`) — the per-session view exists and is good; what is missing is the **cohort** view that makes a trend visible. Read path is `SessionLookupIndex` + `GSI1PK` with a `GSI1SK BETWEEN` range (**always** date-bound that query — `project_prod_cache_write_premium` records what omitting it costs).
- **Effort × Impact**: S × H for the one-off sweep (a read-only script over `C#` rows; the projection is already content-free). M × H if it earns a standing cohort panel.
- **Subtracts**: no on its own — but it is the thing that lets us *close* cost items on evidence instead of leaving them open, and it already closed one.
- **Status**: open — **run the sweep before the next cost decision.** The honest framing for the review: most of `7f5f207f` was an expensive conversation, not a bug, and its two real regressions were already fixed. The value was not the verdict, it was that one anatomy overturned a queued decision. Do that across a month of sessions.
- **Status 2026-10-02**: **question 2 ran on 2026-09-27, off-repo** (34,891 rows; see the PR-5 entry below for the result, which reversed that item's recommendation). Questions 1, 3, 4 and 5 and the `missCause` labelling did not run, and the script was not committed. reviews/2026-10-02.md ▸ #5 asks for the script in `backend/scripts/`, the remaining four answers, and says this is the last carry before `missCause` is declined.

### [2026-09-21] Standing watch — Strands' first-party `ContextManager` as it converges on what our compaction does
- **Source**: conversation with Phil, 2026-09-21 — *"keep eyes on the compaction features delivered by Strands."* Prompted by research/2026-09-18 ▸ Strands, which reported the context-manager/offloading stack "fully released in 1.56.0" (#4118/#4146/#4187/#4231/#4254/#4282). **That framing is misleading and the correction is the headline here.**
- **⚠️ It is already in our pin. Read this before planning a bump around it.** Everything below was read on disk from `backend/.venv/.../strands/_context_manager/` at **1.55.0**, our current pin — `context_manager.py`, `stash.py`, `strategies/offload/{base,drop,summarize,truncate}.py`, `methods/`, `modes/agentic/`, `retrieval_tool.py`. 1.56.0 did not *release* the stack; it finished it. The 1.56 additions are strategy presets + agent rewire (#4282) and **session-manager integration (#4254)** — the last being the one that matters, since our compaction lives inside `TurnBasedSessionManager`. **Evaluating this is not gated on the 1.56 bump**, which is separately blocked as a paired pin with `bedrock-agentcore>=1.23.1`.
- **What it actually is** (better designed than the 2026-05-18 decline assumed):
  - **Dual trigger, and the proactive path is cost-aware.** `BeforeModelCallEvent` runs the pipeline on `event.projected_input_tokens` — the number Strands already has, so **no extra CountTokens call**. Separately `AfterModelCallEvent` recovers from `ContextWindowOverflowException` with up to 3 retries (`event.retry = True`). Ours is proactive-only; overflow is an error we surface.
  - **A strategy pipeline, not a summarizer.** Defaults: `Offload.truncate("tool_results").when(threshold=2500)` then `Offload.summarize("*").when(threshold=1000, utilization=0.85)`, with `EmergencyTruncateStrategy` always appended last — it recomputes utilization and only fires if still overflowing. Utilization is recomputed after every strategy that acts.
  - **Block-level, not message-level.** `_replace_block` swaps an oversized *content block* for a summary, so a 90k tool result shrinks without dropping the turn — exactly the `compaction_floor_unreachable` case our PR-4 exists for.
  - **Nothing is discarded.** A `Stash` captures content on `MessageAddedEvent` *before* offload and auto-registers a retrieval tool; `strands/storage/s3_storage.py` ships as a backend. The retrieval tool enters `toolConfig` **once at agent construction** via the Plugin mechanism — *not* through `extra_tools`, so it does not force the per-turn agent rebuild that neutered our own `document_read` offload path (#1147's readout item 1).
- **Status of the standing decline** (`decisions.md` [2026-05-18], which required a migration design covering four things ours does): **one dissolved, one partial, two intact.** ✅ tool-content truncation is now built in (`Offload.truncate("tool_results")`). ⏳ DynamoDB checkpoint state — partial: the Stash persists *content*, not our checkpoint/truncation anchor; #4254 may narrow this. ❌ AgentCore-Memory LTM summary retrieval — still ours. ❌ the `compaction` SSE-once invariant — still ours, no upstream equivalent. **The decline stands as written**; the gap is about a third of what it was in May.
- **Four traps, all verified on disk:**
  1. **⚠️ It rides `context_window_limit`, which we have just found broken.** `estimate_utilization()` divides by exactly the value Strands' built-in table puts at **1,000,000** for `us.anthropic.claude-sonnet-4-6` while our catalog says **200,000** (inherited from `claude4xDefaults()`), and which is `None` for Astra, GPT-5.6 Sol, Kimi K3 and DeepSeek → `DEFAULT_CONTEXT_WINDOW_LIMIT = 200_000`. Adopting this makes that discrepancy govern **when compaction fires**. Issue #267 becomes a hard prerequisite, not a tidy-up.
  2. **⚠️ The Stash is namespaced per `(session_id, agent_id)`** — `{STASH_PREFIX}/{session_id}/scopes/agent/{agent_id}`. `CLAUDE.md`'s rule is that one session can be served by more than one Agent, and an `@`-mention builds a second. That agent gets a **different stash namespace** and cannot retrieve what the first offloaded — the model holds a reference it cannot resolve. Same bug class as #741/#751, structural rather than accidental here. Upstream **#4367**'s `NAMESPACED` sentinel is aimed at exactly this; it is the single most important issue to watch.
  3. **In-place block mutation vs. our byte-stability contract.** Strategies mutate `agent.messages` content in place; Strands has no notion of our persisted truncation anchor. This is the real migration work and the reason the decline's third condition is only *partly* dissolved.
  4. **`Offload.summarize("*")` targets user text too**, against our standing requirement to preserve user instructions and constraints verbatim (kaizen 2026-05-29, now `compaction_summary`'s prompt). A configuration, not a blocker — but not the default.
- **The incremental path nobody has proposed.** The pipeline is **composable**, and we already subclass the vended `ContextOffloader` in `agents/main_agent/core/tool_result_offload.py`. We could adopt `Offload.truncate("tool_results")` as one strategy while keeping our checkpoint, summary, LTM retrieval and SSE layer on top — testing the integration at low blast radius long before anyone writes a full migration design.
- **⚠️ Ordering: the harness comes first.** Moving compaction onto this means replacing our cut with a different cut, and the only way to know whether the new one is as good is a paired-arm comparison — slice 1 of `docs/kaizen/scoping/2026-09-21-quality-veto-harness.md`, which works here unchanged (two policies, same authored transcript). Migrating without it swaps an unmeasured cut for a differently unmeasured one, on a stack whose quality veto is already waived.
- **Surface**: backend — `agents/main_agent/session/{turn_based_session_manager,compaction_policy,compaction_summary}.py`, `core/tool_result_offload.py`, `core/agent_factory.py` (`plugins=` already plumbed); the `strands-agents` pin.
- **Effort × Impact**: L per check × H when a piece lands — each landing deletes code we currently maintain.
- **Subtracts**: yes, by construction. This entry only ever proposes removals; a cycle that finds nothing upstream leaves it open at the cost of one scan.
- **What to re-check each cycle** (keep this list; tick items rather than re-deriving):
  - ⏳ **#4367** — `NAMESPACED` stash sentinel. Until it lands, trap 2 blocks any adoption that offloads content we expect to retrieve, because `@`-mentions are a shipped feature.
  - ⏳ **#4254 session-manager integration** — read it on the 1.56 bump and record whether it addresses our checkpoint-persistence gap or only Strands' own `RepositorySessionManager`.
  - ⏳ Whether any strategy gains an **event or callback** on cut (our `compaction` SSE-once invariant, gap 4).
  - ⏳ Whether the **offload/LTM** side grows a retrieval hook that could carry AgentCore-Memory summaries (gap 3).
  - ⏳ `strands/storage/s3_storage.py` vs. our own S3 backend in `tool_result_offload.py` — if upstream's is equivalent, that is a deletion.
  - ⏳ Diff `_context_manager/` on **every** Strands bump. It is marked *"Internal implementation. Public experimental API is re-exported from `strands.experimental.context_manager`"* — an experimental surface we would be building on, so churn is expected and is itself the signal.

### [2026-09-21] The cheap quality veto does not exist — the query was already built, and the substrate is empty
- **Source**: measured today against prod and dev. reviews/2026-09-18.md ▸ Proposal #3 recommended "**Ship the cheap version this week**… #1142/#1145 just shipped `F#` down-thumb rows, so a comparison across turn classes is available today with a **query, not a build**." Both halves of that sentence are wrong, in opposite directions.
- **The query was already built.** `GET /admin/feedback/fleet?days=N` (`admin/feedback/fleet.py:197`) already emits `arms.turnClass`, bucketed by `costs/service.py:88` `turn_class()` with exactly the precedence the offload spec §6.1 asks for — **full > retrieved > digestOnly**, chosen so a call that pulled pages back does not fall into the digest arm and leave `retrieved` permanently empty. Nothing needed building. The review proposed writing a query that had shipped in the same epic it was reviewing.
- **The substrate is empty, and that is the blocker.** Every `F#` row in **prod**, 1.23.0 → now: **13 rows — 1 explicit thumb (a down, written 2026-09-21T15:23Z) and 12 implicit `copy` rows, 0 `continue`**; 3 on 09-20, 10 on 09-21 (`scan … begins_with(SK, "F#")`, 95,415 rows scanned). **Dev over a 30-day window: 1 thumb**, and it lands in the `none` turn class. Fleet-wide that is **~0.7 thumbs/day**.
- **What that does to the gate.** `DEFAULT_MINIMUM_N = 20` per arm, and arms under it report `downRate: null` with `belowFloor: true` — by design, per response-feedback spec §9. The gate needs **three** document arms populated (full / digestOnly / retrieved). At 0.7 thumbs/day fleet-wide, a *single* arm reaches n=20 in ~29 days **only if every thumb in the fleet landed in it**; attachment turns are a minority of traffic, so the digest-only and retrieved arms are **months** out, not the "this week" the review recommended. Arms are built from **explicit rows only** (`fleet.py:168` skips non-explicit), so the 12 copy rows do not help — §10's rule that the two are never summed is doing exactly what it should.
- **The `document_read` path is the same story from the other side**: the eval sampler's input queue is the `FEEDBACK#down` GSI read, so the AgentCore Evaluations judge is starved by the same 1 row.
- **Surface**: none as a build. `apis/app_api/admin/feedback/fleet.py` (`DEFAULT_MINIMUM_N`, `FEEDBACK_ARM_MINIMUM_N`), `docs/specs/document-offload-evaluation.md` §2/§4.2, `docs/specs/compaction-model-relative-thresholds.md` §5.
- **Effort × Impact**: S × H — the decision is prose in two specs; the cost of not making it is that both stacks stay in prod with their stated vetoes neither run nor waived, indefinitely, while everyone believes a cheap check is available.
- **Subtracts**: yes — a recommendation that cannot be executed, and the belief that the outcome signal is close to usable.
- **Status**: **branch 1 taken 2026-09-21** — waivers written into `compaction-model-relative-thresholds.md` §5 and `document-offload-evaluation.md` §2/§4.2; the two parent entries are resolved below. What stays open is the arrival rate itself and the unbuilt harness (trigger 1 on both waivers). ⚠️ **The window the specs named had already closed** — 1.23.0 shipped both stacks to prod on 2026-09-20, so this is no longer a gate to run before a default change; it is a retroactive measurement or a waiver. Three honest branches, and the review should pick one rather than defer a fourth time:
  1. **Waive, in writing, in both specs** — state that the veto did not run, why (no harness, and the outcome instrument carries ~0.7 thumbs/day against a floor of 20), and what would reopen it. A gate documented as waived tells the next reader what happened; a gate merely unrun reads as passed. **Recommended**, because it is true today and costs nothing.
  2. **Build the §4.3 harness** — the deferred option, now the *only* one that can answer the question this quarter, since it does not depend on user thumbs at all. Revisit 2026-10-02 as already scheduled.
  3. **Raise the thumb arrival rate first**, and treat the veto as blocked on it. ⚠️ Do not do this by lowering `FEEDBACK_ARM_MINIMUM_N` — that manufactures a rate from n=3 and is exactly the "quality score" §9 forbids. The honest version is a product change to the affordance (thumbs reveal on hover since `616e9fc7`, which is a discoverability floor), measured against the copy signal's ~12/day as the upper bound on how many users are engaging with a response at all.
- **Do not re-propose "run the cheap version with a query"** without new arrival-rate data. The query exists; the data does not.

### [2026-09-21] The two verification rules that did NOT ship with the POC-loop retirement
- **Source**: residue of the [2026-09-04] entry, resolved 2026-09-21 with only part (a) shipped. Kept as its own entry so the remainder does not vanish with its parent.
- **Surface**: skills — `.claude/skills/kaizen-research/SKILL.md` (the internal-audit section), `.claude/skills/kaizen-review-prep/SKILL.md` (queue resolution rules).
- **Effort × Impact**: S × M
- **Subtracts**: yes — two classes of unreproducible claim.
- **Status**: open — **(b)** every internal-audit number must be produced by a command **quoted in the doc**; three reproduction failures in two cycles (the 2026-08-28 Price List API result, "zero CI failures in the window" when there was one, `@angular/core 21.2.17` against a tree reading `21.2.19`) against one section that already quotes its method — the version-pin table — and is the most reliable in the doc. A rate/price/capability figure destined for code needs two independent sources or an explicit `⚠️ single-source` marker. **(c)** never resolve a *flaky* entry on a consecutive-green count — only on a root-cause fix or an explicit "accepted flake, N/month" note. ⚠️ Same authorship constraint as its parent: these are skill-file edits, so they need Phil in the session.

### [2026-09-21] Re-enable context attribution on the OpenAI surfaces once a native token count is served
- **Source**: measured while validating Kimi K3 (PR #1212). `ContextAttributionHook` derives `toolTokens` as `projected_input_tokens - count_tokens(system + messages, no tools)`. Those are the same estimator **only on Bedrock Converse**, where `BedrockModel` implements a native CountTokens. On `bedrock-responses` / `mantle` the model is an `OpenAIResponsesModel`, whose `count_tokens` consults the native endpoint only when `use_native_token_count` is set — and **that endpoint is not served on bedrock-runtime's OpenAI surface**: enabling it makes `count_tokens` return `None` (measured against `us.moonshotai.kimi-k3`, us-west-2, 2026-09-21; Strands returns None rather than raising, so it would poison the arithmetic silently). Unset, it falls back to chars/4.
- **The evidence it was wrong, not merely coarse**: one live Kimi K3 session reported `prefixTokens.tools` of **13,967** then **7,145** on consecutive turns with a byte-identical `toolConfigHash` (`8f6647f7f7`) — a 2x swing on the number whose entire job is saying what fills the window. Forcing *both* sides through `count_tokens` makes the residual exactly stable (5,882 short conversation, 5,882 long, **+0 drift**), which confirms the cause is the estimator mismatch and not the tools.
- **What shipped instead**: `_token_count_is_authoritative(model)` skips the split (and its two CountTokens calls) wherever the counter is a heuristic, on the principle the file's attachment guard already states — an absent `prefixTokens` reads "not tracked", a wrong one corrupts every share computed from it. Bedrock Converse models — including the default Haiku 4.5 — are **unchanged and keep full attribution**.
- **What is NOT lost on the gated models** (worth restating, because "no attribution" reads scarier than it is): every cost figure, `cacheStatus`, `wastedUsd`, the chat context meter (`lastContextTokens` = input + cacheRead + cacheWrite, summed from real usage), `contextWindow`, per-call `tokenUsage`, quota. Only the system/tools/messages *split* is withheld.
- **The trigger to revisit** — any one of these flips it back on, and the change is deleting a guard:
  1. bedrock-runtime's `/openai/v1` begins serving an input-token-count endpoint (today: returns nothing, hence the `None`);
  2. Strands ships a real counter for `OpenAIResponsesModel` / `bedrock_mantle_config`, or exposes the projection's own estimator so both sides can share it;
  3. `BeforeModelCallEvent` exposes the provenance of `projected_input_tokens`, which would let us compute the split only when the two sources are known to agree.
- **Probe to re-run each cycle** (cheap, ~2 calls): `build_bedrock_responses_model(...)`, `update_config(use_native_token_count=True)`, `await count_tokens(...)` — a non-`None` return means item 1 has landed. Also diff `strands.models.OpenAIResponsesModel.count_tokens` on version bumps.
- **The fallback if the upstream never arrives**: put *both* sides on `count_tokens` and publish the partitions as **shares** rather than absolute tokens. Stable and self-consistent (proven above), but it relocates the estimator error into `messages` instead of tools unless the displayed total also comes from the same estimator — so it needs a deliberate UI decision, not just a backend swap. Do not ship it as a silent substitution.
- **Surface**: `agents/main_agent/session/hooks/context_attribution.py` (`_token_count_is_authoritative`), `apis/shared/models/bedrock_responses.py`, `strands` pin.
- **Effort × Impact**: S × M — deleting the guard is trivial; the impact is restoring per-conversation attribution for the whole GPT-5.6/GPT-6/Kimi family, which is the data the cost-effectiveness work reads to find engineering efficiencies.
- **Subtracts**: yes, when it lands — the guard and its tests go away rather than accumulating.
- **Status**: open — re-check on each Strands bump and each Bedrock Responses announcement.

### [2026-09-18] Document offload — the prod readout: five numbers, what each decides, and the one that is probably zero
- **Source**: same sweep. Live dev run confirmed the full lifecycle (turn 1 **full** → turn 2 **digest-only** → turn 3 **retrieved** via `document_read(page_range="44")`, 170 ms → slice aged on schedule at `DOCUMENT_SLICE_MAX_TURNS=2`), and measured the prefix collapsing **109.1K → ~15K** on one session.
- **Surface**: backend — `C#` rows (`hasDocuments` / `documentCount` / `documentTokens` / `documentDigests` / `documentSlices` / `documentReads`), `compactionEvents[].kind` ∈ {`document_stripped`, `document_rehydrated`, `document_offload`}, `S#` rollups (`fullDocumentCalls`, `digestOnlyCalls`, `documentReadCalls`, `documentReadPages`), `F#` feedback rows (#1142), EMF in `AgentCoreStack/Compaction`, `GET /admin/costs/sessions/{id}/calls`.
- **Effort × Impact**: S × H — every field already ships; this is a query session, not a build.
- **Subtracts**: no.
- **Status**: open — run after the epic reaches prod and has a week of attachment volume (~50 attachment sessions/week at the audited rate, so plan 2–4 weeks for anything cost-shaped).
  1. **Is PR-4 doing anything at all?** Count `document_offload` events. **Predicted ≈ 0** — measured in dev: `document_read` is itself an `extra_tool`, so the agent is rebuilt every turn, restore runs every turn, and the *restore* path (PR-3) reaches the document before the live offload ever can. The admin anatomy page diagnoses this itself (`AGENT_CACHE_BYPASS`). If it is ~0, then **all** the benefit is PR-3 and `DOCUMENT_OFFLOAD_PIN_TURNS` is inert code — which changes what to keep, and per evaluation spec §4.2 "a win with zero offload events is a confound, not a result."
  2. **Did the recovery path reach users?** `document_stripped` should fall to the unmatched residue (direct base64 attachments, deleted files) and `document_rehydrated` should carry the rest. Re-upload rate (same filename ≥2× in a session) **14% → target <3%**; this is the one metric PRs 1–3 move on their own.
  3. **Is the digest the right size?** `documentReadCalls` per attachment session against the health band **≈0.3–3**. Near zero means the digest is answering unaided (suspicious — or the model is guessing); >3/turn means it is too thin.
  4. **Was the offload ever wrong?** `document_offload` events with `cacheGapSeconds` under the cache TTL: **target zero**; any non-`hard_ceiling` (`over_ceiling` before #2547) / non-`prefix_changed` one is the paid-when-free guard breaking.
  5. **The outcome signal, for the first time.** Down-thumb rate split by turn class (**full** / **digest-only** / **retrieved**) from the `F#` rows joined on `(sessionId, messageId)`. This is what PR-7 was built for and what every previous cost change on this platform shipped without. Report with `n` per class; per response-feedback spec §9 it is a *comparison between arms*, never a quality score.

### [2026-09-18] Document offload — recalibrate `PDF_PAGE_TOKEN_ESTIMATE` from prod rows (the six findings are all fixed)
- **Source**: same sweep. #1147 fixed two of six findings — `documentTokens` was counting bytes, not PDF pages (**13.7× low**: 6,894 reported against ~94K measured, because Bedrock dual-encodes each page as an image), and `DOCUMENT_READ_ENABLED` did not reach the restore or offload paths.
- **Surface**: backend — `apis/shared/files/document_tokens.py` (`PDF_PAGE_TOKEN_ESTIMATE`, env-tunable); `apis/shared/files/document_read.py` (`_compile`/`_grep_lines`); `apis/shared/files/models.py` (`INLINE_ATTACHMENTS_MAX_TOTAL_BYTES`); `apis/shared/files/document_digest.py` (`render_digest`); `apis/app_api/admin/costs/` (`prefixTokens`).
- **Effort × Impact**: S × M each.
- **Subtracts**: no.
- **Status**: **all six findings fixed** (`82e0587d`, `10e511e5`, `71b0fdfb`, `e196a00e` — all on PR #1147). What remains is the one thing that needs prod data:
  - **✅ FIXED 2026-09-18 (`71b0fdfb`)** — ReDoS in `document_read` pattern mode. `catastrophic_pattern` refuses the nested-quantifier family up front (searched literally instead, with a `pattern_note` on the payload; 7/7 dangerous shapes flagged, 0/13 false positives), and `DOCUMENT_READ_PATTERN_BUDGET_SECONDS` (default 2.0) bounds the walk for shapes it does not catch. **Residual, by construction:** a single `re.search` still cannot be interrupted — CPython exposes no cancel and the scan runs in a worker thread where signals are unavailable — so the budget is a backstop, not a guarantee. The complete fix is the `regex` module's native `timeout=`; it is installed transitively but **not declared**, so adopting it is a dependency decision needing approval. Re-open only if `timed_out` payloads show up in prod.
  - **Recalibrate the per-page constant.** The 1,500 default was fitted to a single dev PDF (1,500 vs 1,573 actual/page, deliberately ~5% low because it gates an eviction). Once prod has attach turns, fit it against `cacheWriteInputTokens` minus `prefixTokens.system + prefixTokens.tools` on rows where `documentsAttached = 1`. It is an env var — no deploy.
  - **✅ FIXED 2026-09-18 (`e196a00e`)** — `INLINE_ATTACHMENTS_MAX_TOTAL_BYTES` default 7,500,000 → **7,000,000** (encodes to 9,333,336, ~666 KB of headroom under the 10 MB event quota). Still far above prod's p90 attachment cluster (2.58 MB), so no real turn is newly trimmed. Watch `AttachmentTurnOverQuota` in prod anyway — a `SessionException` hole in history would mean the quota is stricter than the decimal reading.
  - **✅ FIXED 2026-09-18 (`e196a00e`)** — the digest cap is now hard: escape first, cut on an entity-safe boundary (`&amp;` never left as `&am`), and drop the abstract entirely rather than overshoot. Only the opening tag — the `document_read` handle — may outlive a budget too small for anything else.
  - **✅ DIAGNOSED + GUARDED 2026-09-18 (`e196a00e`)** — not an off-by-one. `toolTokens` is a **residual** between two independently sourced counts, `full` (Strands' projection) minus `no_tools` (our own CountTokens call), so any disagreement about how a content block is counted lands wholly in it. The arithmetic is conclusive: 106,756 − 12,516 = **94,240**, against a document measured at ~94,485 — the entire document attributed to tools, because Bedrock counts a PDF page as an image *and* a text layer and the two sources did not agree. The counting disagreement is Bedrock/Strands behaviour we do not control, so the split is simply **not computed while inline document or image bytes are in context** and is taken on a later clean turn; absent reads "not tracked", which a wrong number does not. A digest is text, so attachment sessions still get the field from turn 2. **Residual question for the prod readout:** whether `full` and `no_tools` disagree on *images* too — if `prefixTokens` goes missing on image-only sessions for more than the attach turn, that is the tell.
  - **`compaction_policy._block_tokens` has the same PDF blind spot** #1147 fixed elsewhere, and was deliberately left alone: it rescales to measured history and drives cut thresholds, so changing it moves when compaction fires. Its own decision.

### [2026-09-18] Sweep the cacheable prefix for derived and relative values — and close the last daily boundary
- **Source**: research/2026-09-18.md ▸ Idea #3 — Claude Code 2.1.275 (*"a restored memory file's age note changing between requests after a compaction or resume, which caused prompt cache misses"*), 2.1.269, 2.1.273 — https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md — plus our own `9f246cb7`
- **Surface**: backend — `agents/main_agent/utils/` (`get_current_date_pacific()` + the `SystemPromptBuilder` tail), `session/turn_based_session_manager.py` (truncation anchor), `session/document_rehydration.py`, `apis/shared/sessions/messages.py`, and the resume path in `inference_api/chat/routes.py`
- **Effort × Impact**: L–M × M–H
- **Subtracts**: yes — the final *scheduled* prefix rewrite, and an entire category of cache invalidation that currently has no detector even though we already own the instrument
- **Notes**: Claude Code shipped **four** fixes for this bug class in one week, all the same shape: a non-content side event silently mutating the cacheable prefix. I checked the obvious paths and found no live instance today — the point is to make it a **test** rather than an observation, because it is exactly what a future feature adds without noticing. ⚠️ `9f246cb7` took the date line from 24 rewrites/day to 1; a session open across **Pacific midnight** still re-pays the whole prefix once. Either drop the date from the cacheable segment or place it after the last cachePoint. ⚠️ Pair with Claude Code's other finding — a context meter double-counting advisor-tool turns fired auto-compact at **half** the real window — by asserting our per-turn context size for tool-heavy turns tracks CountTokens. Over-counting is a pure cost bug and it fails silently. ⚠️ CountTokens rejects `us.*` ids, so that assertion needs a `global.*` id or an alternative estimator.
- **Status**: open

### [2026-09-18] Fix the MCP Apps header's tool display name — `title` → `annotations.title` → `name`
- **Source**: research/2026-09-18.md ▸ Idea #4 — https://github.com/modelcontextprotocol/ext-apps/pull/778 (opened 2026-09-18, fixing ext-apps #767). **Narrows the open `[2026-09-11] Retire the ClientSession monkeypatch via _meta serverInfo` entry** — this is an independent, shippable piece of the same header
- **Surface**: backend (`apis/shared/mcp_apps/ui_resource_store.py:215`, `card_store.py:160`, the `toolName` derivation feeding both the header-only shell and the full `ui_resource` emit) + frontend (App frame header component)
- **Effort × Impact**: L × M
- **Subtracts**: no — addition, justified because the wrong string is **persisted with the resource** and survives reload: the App frame header shows `raw_tool_name` while the tool rail immediately beside it shows the friendly title, and the two disagree permanently
- **Unlocks**: spec-conformant App headers on the precedence every other MCP host is converging to — a prerequisite for the eventual `_meta serverInfo` migration rather than a competitor to it
- **Notes**: ✅ **Verified against our tree** — `apis/shared/mcp_apps/` contains no `title` or `annotations` handling at all. ⚠️ The upstream PR is **open, not merged**; the precedence comes from the base MCP schema, not the PR. ⚠️ While in this file: `ext-apps` v2.0.0 changed host-facing error codes (`-32002` → `-32602`, `-32603` → `-32602`) and removed the `MCP error N:` message prefix — the App-error chain from #1009/#1013 was built substantially on message text and deserves a grep in the same PR.
- **Status**: open

### [2026-09-16] Decide PR-5 (selective 1h TTL on the static prefix, #1132, flag OFF) — a dev week AFTER the hourly system-prompt tick fix
- **Source**: measured — `backend/scripts/probe_static_prefix_ttl.py` in dev-ai, 2026-09-16, Haiku 4.5. **420 s gap:** Bedrock honors `ttl: "1h"` on the tools+system points — 1h arm second call read 5,924 / wrote 327 (message segment only) vs the 5m arm re-writing all 6,251; pair **12% cheaper**. **60 s gap:** both arms warm; 1h arm **+$0.005157**, exactly the 0.75×-base premium on the first write with nothing to recover. Both recorded in the thresholds spec §6 PR-5 and the probe docstring.
- **Surface**: backend — `core/model_config.py` (`static_prefix_cache_ttl`, `CacheConfig(system_prompt_ttl="1h", tools_ttl="1h")`), `apis/shared/costs/calculator.py` (1h writes billed at 2× base from the context-breakdown static size), the `staticPrefixTtl: "1h"` marker on `C#` rows; the hourly `%H:00` tick in `utils/timezone.py` (separate task chip, in progress).
- **Effort × Impact**: S × M — the code is done; the decision is a flag flip. Arithmetic: surcharge ≈ $0.023 per static write on a 28k prod prefix at Haiku rates ($0.042 Sonnet 5); saving ≈ $0.034 / $0.061 per return landing 5–60 min later; pays when such returns outnumber static writes by > ~0.7 : 1. The audit's 36% cold-re-write share says it might; the probe cannot tell.
- **Subtracts**: no — an experiment arm. Deliberately default-off against the flags-default-on house style (#954/#956: never adopt a caching default on inspection).
- **Status**: **recommend DECLINE** (2026-09-21) — the blocking gate is clear (the hourly tick fix landed `9f246cb7`, prod in 1.23.0), but modelling it against a real prod session says the arm loses money, so the dev week should not be spent as written.
  - **Break-even is a SHARE of cache-writing calls, not a prefix size.** 1h writes at 2x base, 5m at 1.25x, a read at 0.1x, so it pays only when `avoided_TTL_misses / calls_that_write > (2 - 1.25) / (1.25 - 0.1)` = **65%**. Session `7f5f207f`: **23%** (10 of 44). The earlier "> ~0.7 : 1" arithmetic in this item is the same number stated as a ratio; what was missing was any measurement of the left-hand side.
  - **Modelled net on that session** (static-only arm, exactly as built): **-$0.78**. Sensitivity to the static prefix: -$0.94 at 25k, -$1.29 at 50k, -$2.00 at 100k, **-$2.41 at 166k**.
  - ⚠️ **The intuition is backwards.** "Our tool prefix is huge, so a 1h TTL must pay" is wrong — a bigger static prefix scales *both* sides of the trade, making the arm more negative. Even a hypothetical 1h TTL on the **whole** prefix (not what is built) saved only $0.68 of $20.47 (3%).
  - **Decide it for free, on data we already hold**: count `cacheStatus` starting with `miss` and `cacheGapSeconds < 3600` over rows with `cacheWriteInputTokens > 0`, per session, over a month. If that share is not north of 65% for a meaningful cohort, close this item and keep the flag off — no dev week, no flag flip. Folded into the fleet sweep item above.
  - Keep the code and the flag: it is a correct implementation of a lever that pays under a usage pattern we do not currently have.
- **⚠️ Status 2026-10-02 — the DECLINE above was REVERSED on 2026-09-27 by a fleet pass that was never recorded here.** The 65% rule used the wrong denominator (all cache-writing calls). The 1h premium is paid only when the static prefix itself is re-written (`calculator.py:102` bills `min(cw, S − cr)`), so the test is avoided-TTL-misses over *remaining prefix writes* against 0.65. Prod fleet, 34,891 `C#` rows, 2026-09-06 → 27, load tests excluded: **0.78**, net **about +$22 over 21 days (~2% of spend)**, 476 of 1,350 sessions positive; `7f5f207f` flips to +$2.23. TTL-expired gaps: 32% at 5–10 min, 31% at 10–30 min, so most 5m misses fall inside 1h. Caveat: only 18% of rows carried `prefixTokens`; the rest were imputed at the 15.8k median. **Recommendation now: decline on SIZE (~$30/month), never on sign — or flag it on in prod for one measured week.** The thresholds spec §6 PR-5 still carries the old number (reviews/2026-10-02.md ▸ Retirement Candidates).

### [2026-09-16] The 28% "neither" cohort — content-class ordering inside the cut is the next compaction lever, if the metrics say the floor is still missed
- **Source**: 2026-09-15 prod cost audit (content-free): of 95 September sessions over 100k, **52 (55%) had a ≥4k-token tool result in the last 3 turns** (→ #1131 intake offload), **25 (26%) an attachment there** (→ document offload, its own item below), **27 (28%) neither** — long sessions (a3b884b1 46 turns, 4cb93e6e 45 turns) whose bulk is old history plus a 23–40k summary.
- **Surface**: backend — `compaction_policy.choose_checkpoint` (today: oldest tool-pair-safe cut under the floor, whole turns), `CompactionFloorUnreachable` / `CompactionRetainedTokens` on the `AgentCoreStack/Compaction` EMF record, `compactionEvents` on `C#` rows once #1130 lands.
- **Effort × Impact**: M × M
- **Subtracts**: no
- **Status**: open — **watch, don't build yet.** PR-1's cut + PR-2's 8k cap should reach this cohort. If `CompactionFloorUnreachable` stays high after a dev week, the lever is evicting old tool results before old prose inside the retained window (content-class ordering), never a deeper protected-tail cut. Also still unbuilt from the spec's §7.2 data points: **retained-estimate vs next turn's measured `contextBreakdown.messages`** (estimator calibration, one number per cut) and **down-thumb rate keyed to turns-since-last-cut** (the first outcome signal joined to compaction; kaizen has listed this counterweight before).

### [2026-09-16] Small follow-ups from the compaction stack (fold into any PR, no new epic)
- **Source**: Phil-initiated — thresholds spec §3.6 / §7 "not in PR-N" notes.
- **Surface**: backend — `apis/app_api/admin/costs/diagnoses.py` (`OVER_COMPACTION_THRESHOLD` still compares against the fixed 100k default; should read the persisted `compaction.policy` map's `ceiling`), `core/model_config.py` (`context_window_limit` is a valid `BedrockConfig` key in 1.55 but needs the catalog window at agent construction — `ModelConfig` has no field for it; only affects Strands' own `estimate_utilization` warning today).
- **Effort × Impact**: S × L
- **Subtracts**: no
- **Status**: open — housekeeping; do when touching those files.

### [2026-09-11] ✅ ANSWERED: `bedrock_cache_points_supported()` STAYS — and it is wrong in the opposite direction from the one we suspected
- **Source**: measured, not read — `backend/scripts/probe_bedrock_cache_point_support.py` (added by this entry) against the pinned strands-agents 1.55.0 and live `bedrock-runtime` in dev-ai/us-west-2, 2026-09-11. **Answers check (d)** of the [2026-09-11] "Retire the hand-placed system `cachePoint`" entry below, and **narrows (c)** of the [2026-09-11] `ClientSession` monkeypatch entry. Does **not** close either — (a), (b) and the `tools_ttl` mixed-TTL evaluation are untouched.
- **Surface**: backend — `core/model_config.py` (`bedrock_cache_points_supported`, the cachePoint-budget comment), `core/agent_factory.py` (the hand-placed system block), `backend/scripts/probe_bedrock_cache_point_support.py`.
- **Effort × Impact**: S × M — the code change is three comments; the value is that two future "obvious" subtractions are now pre-refuted with numbers.
- **Subtracts**: **no, and that is the finding.** The proposal was to delete the predicate. It must stay. The only true subtraction available is its `tools_ttl` half, worth ~1 line.
- **Status**: done for the comments; **open as a standing question about model coverage.**
  - **The tools half is dead weight as of 1.55.0.** `_build_tools_cache_point` applies the identical `_cache_strategy != "anthropic"` test itself (`bedrock.py:579`). `tools_ttl=True` and `tools_ttl=False` produce **byte-identical requests** on a non-Anthropic model. This half is what upstream #4168 closed.
  - **The system half is load-bearing and cannot be retired by any upstream fix.** `format_request` copies `system_prompt_content` verbatim (`bedrock.py:376`) and `_apply_system_cache_ttl` only ever rewrites a TTL — it **never removes a point**. So a hand-placed system cachePoint reaches Bedrock unfiltered, and Bedrock refuses it: `us.meta.llama3-3-70b`, `mistral.mistral-large-2407` and `us.deepseek.r1` all failed, while the identical request without the point succeeded on all three. **The rejection comes from Bedrock, not the SDK** — which is why "#4168 is fixed in our line" was never evidence for deleting this.
  - **⚠️ CORRECTION — the exception name in our own code was wrong for months.** `model_config.py` claimed **`ValidationException`**. Live Bedrock returns **`AccessDeniedException`** — *"You invoked an unsupported model or your request did not allow prompt caching."* research/2026-09-11.md had the right exception and our source comment had the wrong one, which is likely why #4168 read as describing our gate. Fixed in this change.
  - **⚠️ THE REAL FINDING — the predicate is OVER-broad, not over-cautious.** Its docstring asserted *"Anthropic models are the only Bedrock family with prompt-cache support."* **False.** Nova Micro **accepts a system cachePoint and honors it**: 7,203 input tokens → 2, with 7,201 cache-written. Our predicate refuses it, and so does upstream — `_should_cache_system` gates on the same `_cache_strategy == "anthropic"` string test. **Neither we nor Strands will ever place a point on a Bedrock family that can cache but isn't Claude**, and nothing in CI can notice, because the predicate is a string test that keeps returning the same answer while the platform moves underneath it. This is the standing §2a watch's *next* payout, and it is an **addition**, not a subtraction — which is why §2a's "subtraction by construction" framing needs the amendment made in the same change.
  - **⚠️ TRAP, newly measured, relevant to ALL future caching work — Bedrock silently ignores a cache point below the model's minimum.** No error, no cache buckets, indistinguishable from "unsupported". On Haiku 4.5 in us-west-2: **2,351 and 3,911 tokens wrote nothing; 5,202 wrote in full** — bracketing the real floor at **4,096**, which is *twice* the 2,048 the first-party Anthropic docs publish for Haiku. The first cut of the probe sized its prefix from the documented figure and produced a false "does not cache" for our own production model. Any future A/B of a caching change must clear this floor or it measures nothing.
  - **Follow-on — ✅ MEASURED 2026-09-11 against all 54,932 Claude `C#` rows in PROD, and the worry is REFUTED. Do not spend time here.** The hypothesis was that small-prefix agents silently pay full input because both static cachePoints fall under the floor. Prod says caching is working: of turns billing **≥4,096** tokens, the uncached share is **0.1% (Jul) / 1.2% (Aug) / 0.2% (Sep)**. Only **670 rows in the table's entire history** are under-floor uncached, and those are *correctly* uncached — Bedrock will not cache that little from anyone, so there is no saving to recover. **The instrument validated itself on the way:** 2026-04 and 2026-05 read **100.0% uncached**, which is exactly the pre-#471 era before caching was re-enabled, and 2026-06 reads 57.5% as it rolled out. ⚠️ **Do not read a raw uncached count without splitting by month** — the pre-#471 rows are 105M tokens of history and will masquerade as a live leak (they did, in the first cut of this query: $166 of "waste" that evaporated on the time split).
  - **The whole live residual is 283 turns / 3.3M tokens over six weeks, and it is ~90% explained:** **(A) 45% is `/chat/api-converse`** — 206 turns across 3 sessions, the API-key path that CLAUDE.md documents as raw boto3 on the Bedrock branch with **no cachePoints by design**. **(B) 8% is single-turn sessions with a large input**, the exact signature of the documented strands≥1.48 behaviour where a cachePoint is *skipped entirely* when a non-PDF document is the first content block. **(C) 46% is 61 turns across 58 sessions** — ~1 turn each, same attachment shape, **~$5 total at Sonnet 4.6 rates over six weeks.** Nothing systemic.
  - **The one genuine (small) opportunity this surfaced:** the API-key `/chat/api-converse` path bills full input on every turn, forever, because it hand-rolls boto3 and places no cache points. 1.49M tokens in six weeks from **three** sessions. Negligible today, but it scales linearly with API-key adoption and the handler already moved to app-api in #621. File as its own item if API-key traffic grows.

### [2026-09-11] Retire the hand-placed system `cachePoint` — `CacheConfig.system_prompt_ttl` / `tools_ttl` are already in our pin
- **✅ PARTIALLY SHIPPED 2026-09-18** — check **(b) is DONE**: the false 1.51-era invariant at `agent_factory.py` is rewritten and now states the real mechanism (upstream `_should_cache_system()` stands down on `not any("cachePoint" in block …)`; measured on the pinned 1.55.0 to yield exactly ONE system cachePoint with our block present and one without it), and the old claim is explicitly marked *"do not restore it"*. Checks (a) and (d) were already answered. **Still open: (c)** — the `tools_ttl` mixed-TTL evaluation against the 54%-cheaper layered technique, and the **1.55.0 → 1.55.1 patch bump**, which did NOT ship (`pyproject.toml` still pins `strands-agents==1.55.0`). The bump carries #4199 (malformed snapshot IDs) and #4228 (context-manager parity).
- **Source**: research/2026-09-11.md ▸ Top 5 #2 — https://github.com/strands-agents/harness-sdk/blob/python/v1.55.1/strands-py/src/strands/models/model.py + https://github.com/strands-agents/harness-sdk/issues/4168 (**closed 2026-09-04**). **Supersedes the [2026-09-04] "Gate the Strands 1.51 → 1.54 bump on the system-cachePoint collision" entry** — we are already on 1.55.0, so the bump is done and only the collision question remains. Merge them at review.
- **Surface**: backend — `core/agent_factory.py:213-224` (the hand-placed system `cachePoint`; the now-false comment at :222), `core/model_config.py:375-400` (`strategy="auto"`, the `bedrock_cache_points_supported()` gate, the ~40-line cachePoint-budget comment at :380), `backend/pyproject.toml:59,74`.
- **Effort × Impact**: M × H
- **Subtracts**: yes — the hand-placed `SystemContentBlock`, the ~40-line comment defending it, a comment asserting a false invariant, and possibly `bedrock_cache_points_supported()`. The library-native subtraction this skill weights for, finally payable.
- **Status**: open — **the standing §2a caching watch finally paid out, and the payout is already inside the version we pinned three days ago.** `CacheConfig` at 1.55.0/1.55.1 carries `strategy`, `ttl`, **`system_prompt_ttl: bool | str = True`**, `cache_key`, **`tools_ttl: bool | str | None`**, and `strands/models/_openai_cache.py` exists. Four checks: (a) does `strategy="auto"` + `system_prompt_ttl` place the point our block places — delete ours if so; (b) rewrite `agent_factory.py:222`, which asserts *"auto strategy strips only message-level cachePoints, never system ones"*, a 1.51-era fact; (c) evaluate `tools_ttl` against the layered mixed-TTL technique the [2026-08-14] cookbook entry measured at **54% cheaper** upstream — previously blocked, now reachable; (d) ~~re-test whether `bedrock_cache_points_supported()` is still load-bearing now #4168 is fixed in our line~~ — **✅ ANSWERED 2026-09-11, measured: KEEP IT.** See the entry at the top of this queue. The tools half is redundant with upstream; the **system** half is not retirable by any upstream fix, because Bedrock — not the SDK — rejects the point with `AccessDeniedException`. Do not re-propose deleting it. **(a) is also now partly answered**: upstream's auto-injected system point only arms on `_cache_strategy == "anthropic"`, so deleting our block would silently drop the system cachePoint on any non-Claude Bedrock model we ever add. Also bump 1.55.0 → **1.55.1** (patch-only) for #4199 (malformed snapshot IDs) and #4228 (context-manager parity). **De-risking fact:** upstream's docstring says a hand-placed system cache point is *"honored rather than doubled"*, so an incremental migration will not double-write. ⚠️ **Never adopt a caching default on inspection alone** — #954 shipped on a wrong premise and measured **57% more expensive** live before #956 reverted it. `backend/scripts/probe_gpt56_cache_rates.py --mode both --grow-history` is the gate. ⚠️ The reference repo runs 1.54 green and **does not hand-place a system cachePoint at all** — their green build is not evidence for us; they have nothing to collide. ⚠️ On upstream `main` but unreleased: `cache_key` widens to `str | Literal[False] | None` and **auto-derives `strands-<session_id>`** when a session manager is present — that is `build_prompt_cache_key()` retiring on the next minor, not this one. ⚠️ Also on `main`: a first-party context-manager/offloading stack (#4254, #4187, #4146, #4118, #4231) that will collide with `ContextOffloader` — the decisions log forbids a bare "delete ours" proposal, so watch it, don't adopt it piecemeal.

### [2026-09-11] Retire the `ClientSession` monkeypatch via `_meta` `serverInfo` — without waiting on `server/discover`
- **✅ PARTIALLY SHIPPED 2026-09-18** — the urgent half is closed. `backend/pyproject.toml` now carries `constraint-dependencies = ["mcp<2"]` with a comment recording the whole mechanism (Strands 1.55.0 declares `mcp>=1.23.0,<2.2`, so the resolver was free to cross a major under a symbol patch never tested against it; the failure mode is silent — App-frame headers go generic, not an ImportError). **Still open: (b)/(c)** — migrating the header onto `ext-apps` v2.0.0's documented `io.modelcontextprotocol/serverInfo` in result `_meta` and deleting the patch. Deferred in reviews/2026-09-11.md until **2026-09-25** — not yet due. ⚠️ Still unverified: whether our Gateway targets and Lambda FastMCP servers actually populate that field.
- **Source**: research/2026-09-11.md ▸ Top 5 #5 — https://github.com/modelcontextprotocol/ext-apps/releases/tag/v2.0.0 (2026-09-08) + the MCP-client changes in https://github.com/strands-agents/harness-sdk/releases/tag/python%2Fv1.55.1. **Narrows the open [2026-09-04] "Migrate the MCP Apps host off `initialize` to `server/discover`" entry** — this is the half available now; keep that entry for the rest.
- **Surface**: backend — `integrations/mcp_apps.py:23-32` (the `ClientSession` symbol patch) and `:673` (the `serverInfo` capture); the App-frame header fields (`serverName`, `icon`, `toolName`) on the `ui_resource` event.
- **Effort × Impact**: M × M
- **Subtracts**: yes — a monkeypatch on a Strands internal, taken *because* the SDK offered no hook, on a class Strands is **actively changing**: this week alone an httpx2 adapter (#4183), an `mcp` floor relaxed to `<2.2` (#4151), SEP-2663 tasks (#4125), and changed `load_servers` defaults (#4177).
- **Unlocks**: an App-frame header on a standards-blessed field rather than a private symbol, decoupled from the much larger `server/discover` migration (still gated on two unanswered questions: does AgentCore Gateway speak it, does Strands expose it).
- **Status**: open — `ext-apps` v2.0.0's `schema.json` now documents **`io.modelcontextprotocol/serverInfo` in result `_meta`**, which is exactly what we intercept `initialize` to get. ⚠️ **Verify the servers we actually call emit it before deleting anything** — presence in `schema.json` is not evidence any of our Gateway targets or Lambda FastMCP servers populate it; keep the patch as a fallback until they do. ⚠️ **Same release changed host-facing error codes**: a handler-thrown `-32002` now reaches the View as `-32602`, invalid params on `ui/*` move `-32603` → `-32602`, and the `MCP error N:` message prefix is **gone** — grep the app-tool-error chain shipped in #1009/#1013 for code or message-text matching, since so much of it was built on message text. ✅ The MCP Apps **wire protocol is unchanged** in v2.0.0 (bidirectional interop test against 1.7.5), so nothing else in our host path needs touching. ⚠️ Related and new: `mcp` resolves at **1.28.1** in `uv.lock` while latest is **2.2.0** and Strands' floor now permits `<2.2` — the next refreshed resolve could cross a major under this patch.
- **Status 2026-10-02**: (b)/(c) **re-gated on the mcp-2.x migration instead of a date** (reviews/2026-09-25.md ▸ Carried Over). The `_meta serverInfo` path only matters once we speak 2026-07-28. Long run, MCP SEP-3371 (consistent SDK extension points, updated 2026-10-02) is the path that retires the substitution outright. Re-surface when `mcp<2` lifts.

### [2026-09-08] AgentCore Runtime workspaces — give the agent a filesystem; start by mounting the one we already have — ⛔ **S3 BRIDGE BLOCKED** (build attempted 2026-09-11, stopped before any code)
- **Source**: conversation with Phil, 2026-09-08 — **not** from a research scan. Verified against the pinned `botocore` 1.43.68 service model, the AgentCore devguide, and https://aws.amazon.com/blogs/machine-learning/its-safe-to-close-your-laptop-now-hosting-coding-agents-on-amazon-bedrock-agentcore/.
- **Surface**: infrastructure — `CreateAgentRuntime`'s `filesystemConfigurations` (nowhere in `infrastructure/lib` today; ✅ verified zero hits). Downstream: `apis/shared/files/workspace.py` and `agents/builtin_tools/workspace_tools.py` if the two surfaces converge.
- **Effort × Impact**: ~~L–M × M for the S3-mount bridge~~ — **the L–M estimate was wrong and is withdrawn**; the bridge is gated behind a Runtime network-mode migration (Blocker 1 below), so price it as **H × M**. `sessionStorage` remains M–H × H behind the gates below.
- **Subtracts**: **no — and that is not the point.** Filed under `Unlocks`. ⚠️ This is the same feature Phil corrected the framing on **2026-05-10** — AgentCore BYO filesystem was written up then as "replaces future filesystem-staging glue," which is what prompted the dual-lens rule now in both kaizen skills. It was framed subtraction-first *again* on 2026-09-08 and corrected again. Third time, rank it on `Unlocks` or don't file it.
- **Unlocks** — the whole case. Any **one** of the first three justifies building; the fourth is available now and waits on none of them:
  - **Multi-turn work over an uploaded file.** A CSV uploaded once, then five follow-ups; today every turn re-fetches and re-parses. Directly on the cost thesis — attachment conversations are **11% of sessions and 31% of prod spend** ([[project_document_conversations_cost]]) — and a workspace is the only place a parsed intermediate could live between turns.
  - **Artifacts that need a build step.** `artifact-render` is a single-shot Lambda; multi-file bundles, generated assets, a real dependency tree have nowhere to exist.
  - **Long-running scheduled runs.** The best fit in the stack: session identity is already the resume key and no interactive user pays the remount latency. The moment a scheduled prompt is a multi-hour agentic task rather than one turn, suspend/resume stops being a nicety.
  - **The SNR307 "Model C" thesis, if it ever grows a coding-agent-shaped product.** `sessionStorage` + `InvokeAgentRuntimeCommandShell` *is* that substrate; hand-rolling it would be indefensible.
  - **Skill assets** — the brand deck builder already fights this (`template_name` is session-scoped, the template cannot persist as a file).
- **What the API actually is** (✅ verified locally against pinned botocore, not from docs prose). `CreateAgentRuntime` takes `filesystemConfigurations`, a list of four mount flavors: `sessionStorage {mountPath}` (per-session, private), `s3FilesAccessPoint {accessPointArn, mountPath}`, `efsAccessPoint {accessPointArn, mountPath}`, `capacityProviderVolume {mountPath, volumeName}`. Sibling `lifecycleConfiguration {idleRuntimeSessionTimeout, maxLifetime}` is the knob we already know from the idle-reaper work (#827). Compute stops at idle timeout; the filesystem stays and remounts on the same session id. Shell access is separate: **`InvokeAgentRuntimeCommand` is already in our pinned botocore** (one-shot, HTTP/2, 1–3,600s timeout, structured exit code); `InvokeAgentRuntimeCommandShell` is **not** a botocore op — it lives in the `bedrock_agentcore` 1.21.0 SDK at `runtime/shell/` (WebSocket, k8s-style channel framing, 1h max, reconnect by `shellId`). **Corrected 2026-09-11 while attempting the build:** ⚠️ `s3files` is **its own AWS service**, not an S3 bucket access point — ARNs are `arn:aws:s3files:<region>:<acct>:file-system/fs-…/access-point/fsap-…`, with a separate botocore model and separate `aws-cdk-lib/aws-s3files` L1s (`CfnFileSystem`, which fronts an **existing** bucket with an optional `prefix`, plus `CfnAccessPoint`, `CfnMountTarget`, `CfnFileSystemPolicy`). ✅ CDK support is present in our pin: `s3FilesAccessPoint` is on `CfnRuntime` in `aws-cdk-lib` **2.265.0** (`package-lock.json`). ⚠️ **Local trap**: the main checkout's `infrastructure/node_modules` is stale at **2.251.0**, where `FilesystemConfigurationProperty` exposes **only** `sessionStorage` — a local `tsc --noEmit` fails misleadingly. Trust the lockfile, which is what CI installs. Mount-path rules: under `/mnt/` with exactly one level, pattern `/mnt/[a-zA-Z0-9._-]+/?`, 6–200 chars, unique and non-nested; limits are 5 filesystem configs per runtime, of which at most **2** S3 Files.
- **Status**: open, but the **S3 bridge is ⛔ BLOCKED — stop re-proposing it as a cheap infra-only item.** A build was attempted **2026-09-11** (reviews/2026-09-11.md ▸ Proposal #5, scoped read-only with `sessionStorage` explicitly excluded) and **stopped before any code was written**. ✅ The pinned-boto3 gate this entry and the proposal both flagged is **NOT** the problem: `filesystemConfigurations` **is** in pinned botocore 1.43.68 and `s3FilesAccessPoint` **is** in the pinned `aws-cdk-lib` 2.265.0 — **no bump needed**. Two *different* blockers, both verified against the service model and the devguide, kill the scope as written.
  - ~~**The Ship candidate is #4 above** — mount `s3FilesAccessPoint` over the existing `user-files/{u}/{s}/…` layout, infra-only, no new API surface.~~ **Withdrawn 2026-09-11 — not shippable as described.** The convergence story it promised (DynamoDB stays authoritative, metadata-table-first preserved, [[project_session_workspace_tools_spec]]) was never reached, because the mount itself does not hold up.
  - ⛔ **BLOCKER 1 — `s3FilesAccessPoint` requires `networkMode: VPC`; our Runtime is `PUBLIC`.** `inference-agentcore-construct.ts:301` (Browser and Code Interpreter are PUBLIC too). Devguide, verbatim: *"Both S3 Files and EFS require VPC connectivity on the agent runtime."* It further needs S3 Files **mount targets in the same VPC and the same AZ** as the runtime subnets, TCP 2049 in/out between the runtime SG and the mount-target SG, and VPC DNS. The stack's VPC (`network-construct.ts` — 2 AZs, 1 NAT, `PRIVATE_WITH_EGRESS`) exists but the Runtime does not use it. **So there is no "infra-only" version: the real ship candidate is a network-mode migration of the production inference path.** ⚠️ And the failure mode is the worst one on offer — a failed mount returns **HTTP 424 on *every* invocation** (*"all configured file systems mount in parallel — a single failure causes the entire invocation to fail"*), so a misconfigured mount bricks the whole chat path rather than degrading a file feature. See [[reference_agentcore_424_means_container_500]].
  - ⛔ **BLOCKER 2 — the mount is static, so `user-files/{u}/{s}/…` is cross-tenant.** `filesystemConfigurations` is settable only on `CreateAgentRuntime`/`UpdateAgentRuntime`; ✅ verified against the pinned model that **`InvokeAgentRuntime` carries no filesystem override** (`runtimeUserId` exists, but it scopes no mount). One access point = one fixed `rootDirectory` and one fixed POSIX uid/gid, shared by every session — devguide: BYO file systems are *"Shared – multiple sessions and agents access the same data."* Mounting the `user-files/` prefix therefore gives **every session POSIX reads of every user's files** — the exact opposite of this entry's own premise ("the agent gets POSIX reads of files it already owns"), and a worse version of the `allowedAppRoles` failure mode the entry warns about below. Per-user access points cannot rescue it: the config is static and capped at **2** S3 Files access points per runtime.
  - ✅ **Read-only is achievable — but only via IAM.** Recorded so nobody re-derives it: **no `readOnly` flag exists anywhere** — not on `S3FilesAccessPointConfiguration` (`accessPointArn` + `mountPath` only), not on the access point (`posixUser` / `rootDirectory` only), not on the file system. The devguide's own instruction is to grant `s3files:ClientMount` + `s3files:GetAccessPoint` under an `ArnEquals` condition on `s3files:AccessPointArn`, and **"Omit `ClientWrite` if your agent only needs read access."** ⚠️ S3 Files syncs **bidirectionally** with the backing bucket by default, so omitting `ClientWrite` is the actual enforcement lever, not belt-and-braces.
  - **If this is revisited**, the only shape that clears Blocker 2 is a **shared, non-user-specific, read-only corpus** — the *Skill assets* unlock above (the brand-deck templates), which needs no per-user scoping. It still has to pay the VPC migration first, so rank it against that cost rather than as an infra one-liner. `sessionStorage` remains the only mount that needs **no VPC and no extra IAM** — and it is the one gated on the deletion path below.
  - ⚠️ **Not verified in AWS**: the 2026-09-11 session resolved to account `029812070295`, not dev-ai `490617140655` ([[reference_dev_ai_aws_data]]). Every finding above comes from the pinned botocore/CDK models, the repo, and the AgentCore devguide — nothing from the console.
  - **Gates on `sessionStorage`, two of them unresolved.** ⚠️ **Deletion path**: a persistent filesystem holding user files is invisible to our takedown/delete machinery, which is DynamoDB+S3-aware — if a user deletes a conversation, *what deletes the workspace?* Governance blocker, not a detail. ⚠️ **Durability is single-source**: `/mnt/workspace` and 14-day-inactivity retention come from the AWS blog only; the curated devguide index has **no** filesystem-persistence page, consistent with preview. Don't design against those numbers. Also needed: cost per idle conversation (we pin runtime session ids, so conversation ≈ runtime session — multiply before, not after), and a decided convergence story with `workspace_files` (coexist or merge, settled up front, or we recreate the `allowedAppRoles` failure mode where two surfaces disagree).
  - ⚠️ **Naming collision, three ways.** "Workspace" means (a) this — an AgentCore Runtime mount; (b) our `workspace_files` tools, which are DynamoDB-backed and deliberately *not* a filesystem; (c) nothing at all in Strands. ✅ Verified there is **no** workspaces concept in Strands: zero refs in the installed `strands-agents==1.51.0`, zero of 2,482 files in `strands-agents/harness-sdk`, no page in the docs repo (the only hits are an Nx monorepo and a suggested evals folder name).

### [2026-09-08] Strands Snapshots — the missing primitive for branch/regenerate, and a candidate answer to the agent-cache state rule
- **Source**: conversation with Phil, 2026-09-08 — **not** from a research scan. https://strandsagents.com/docs/user-guide/concepts/agents/snapshots/, read against our session-persistence code the same day.
- **Surface**: a new SPA affordance + `apis/inference_api/chat/service.py` (`_adopt_session_conversation`) for the redesign. Explicitly **not** `apis/shared/sessions/models.py:88` (`PausedTurnSnapshot`) or the compaction path — see the audit below.
- **Effort × Impact**: L × M for a branch/regenerate spike; M–H × M for the `_adopt_session_conversation` redesign.
- **Subtracts**: **no.** Filed under `Unlocks` — the audit found nothing to retire, and that negative result is recorded below so it is not re-run, but it is **not** the reason to rank this entry.
- **Unlocks**:
  - **Branch / regenerate / edit-and-resend — a product capability we do not have at all.** ✅ Verified: no regenerate, no edit-and-resend, no conversation fork anywhere in the SPA. `take_snapshot` before a turn + `load_snapshot` to rewind is exactly that primitive, and it is the standard affordance every comparable chat product ships. This is the entry's actual case.
  - **Checkpoint-and-rollback for multi-step agentic work** — save at a milestone, roll back on a bad result. The natural pairing with long-running scheduled runs, and with the AgentCore workspace entry above.
  - **A structural answer to the `CLAUDE.md` rule "never cache session state on an agent instance."** `_adopt_session_conversation` aliases message lists across cached instances because `initialize()` never re-runs on a cache hit — the #741 / #751 shape, which has now bitten twice. A session-scoped snapshot loaded at the head of *every* turn, hit or miss, is the cleaner form of that.
- **Already available — no bump needed.** ✅ In our pinned `strands-agents==1.51.0`: `Agent.take_snapshot` / `load_snapshot` at `strands/agent/agent.py:1543`, types in `strands/types/_snapshot.py`. Preset `"session"` captures `messages`, `state`, `conversation_manager_state`, `interrupt_state`, `model_state`; `system_prompt` is opt-in via `include`. Storage is ours; `app_data` is an arbitrary JSON bag Strands never reads. Positioned upstream as the **manual** counterpart to SessionManager.
- **The subtraction audit, for the record — four candidates, zero replaceable.** Recorded so this is not re-investigated; the name collides with two things we already ship.
  - **`PausedTurnSnapshot`** (`models.py:88`, written by `_persist_paused_turn_snapshot` at `stream_coordinator.py:1616`) — same word, disjoint content. We persist *construction params* (`enabled_tools`, `model_id`, `agent_type`, `enabled_skills`, `mantle_api_mode`, `inference_params`); none is a Strands snapshot field, and `model_state` is provider-internal, not our `ModelConfig`. ✅ Verified the runtime half is already handled: `AgentCoreMemorySessionManager` subclasses `RepositorySessionManager`, whose `sync_agent` persists `interrupt_state` (plus `state` / `conversation_manager_state` / `model_state`) through `SessionAgent` (`strands/session/repository_session_manager.py:113–164`) — so the comment at `routes.py:2222` is **accurate**.
  - **Compaction state** — `conversation_manager_state` looks analogous, but ✅ we configure **no** Strands `ConversationManager` at all (zero grep hits across `agents/` + `apis/`); compaction lives in `TurnBasedSessionManager.initialize()`.
  - **`PreviewSessionManager`** (205 lines re-implementing `SessionMessage` wrapping and message indexing) — the only plausible deletion, ~30 lines. But the agent cache already supplies preview's multi-turn continuity and a snapshot version would not survive a container hop either. Not recommended.
  - **Agent version snapshots** (marketplace, #783–#801) — same word, different object: those version agent *configuration* for publish/rollback, not runtime state.
- **Status**: open. Recommended: **Ship the branch/regenerate spike, Defer the redesign.** ⚠️ **Prompt-cache note, in the feature's favour:** `load_snapshot` restores messages by `copy.deepcopy`, so a round-trip is byte-stable *by construction* — arguably safer than re-deriving history from AgentCore Memory through the sanitizers and pairing repair, which is the divergence `_adopt_session_conversation`'s docstring already warns about. ⚠️ **Counter-gate:** that docstring also says the stale path is a cache **hit**, where nothing runs; a snapshot design must rebind `agent.messages` mid-life on every turn, which it names as what would silently break the alias — `test_second_cache_key_for_a_session_shares_the_conversation` has to be re-reasoned, not just kept green. ⚠️ Making a snapshot the store of record over AgentCore Memory was considered and **rejected**: it breaks LTM extraction wholesale. ⚠️ Upstream limits: `"session"` is the only preset, no schema migration off `"1.0"`, and messages restore verbatim — an untrusted snapshot reaches the model.

### [2026-09-05] Carry the CRIS prefix per environment — `global.*` works in prod, is SCP-denied in dev
- **Source**: live failure in dev while adding GPT-5.6 Luna, 2026-09-05; scope corrected by Phil the same day — **prod is not affected**.
- **Surface**: whatever copies model rows between environments — seed scripts, curated catalog entries in `curated-models.ts`, runbooks. No runtime code.
- **Effort × Impact**: L × L–M — small, but it is a silent failure if missed.
- **Subtracts**: no.
- **Status**: open, and **much narrower than first written**. In dev, `global.openai.gpt-5.6-luna` is denied by an organization SCP on the region-less ARN `arn:aws:bedrock:::foundation-model/...`; the same row edited to `us.` works. **Prod does not have this restriction**, so the spec's Global-CRIS cost preference (~9% cheaper for this family) stands where the spend actually is. The real consequence is a **dev/prod model-id divergence**: a GPT-5.6 row is `us.*` in dev and can be `global.*` in prod, so anything that copies a row between environments must carry the prefix per environment rather than assume one id works in both. ⚠️ **Method note:** `aws iam simulate-principal-policy` does **not** evaluate SCPs — every simulation of the dev runtime role returned `allowed` while the real call was denied. An SCP deny is only observable by invoking. ⚠️ Direction is the opposite of the Claude rule of thumb, where `us.*` costs ~10% *more*.

### [2026-09-05] Standing watch — retire our hand-rolled prompt-caching code as Strands' `CacheConfig` converges
- **Source**: conversation with Phil, 2026-09-05 — **not** from a research scan. Raised while shipping the GPT-5.6 caching epic (#945, #949, #951, #954, #956, #959): *"my hope is that the default caching config replaces any custom code we have added around openai/gpt caching."* Added as a recurring lens in `kaizen-research/SKILL.md` §2a rather than a one-off idea.
- **Surface**: backend — `apis/shared/models/usage_normalization.py`, `apis/shared/models/bedrock_responses.py`, `apis/shared/observability/prompt_cache.py`. Plus the `strands-agents` pin.
- **Effort × Impact**: L per check × M–H when one lands — each landing **deletes** a module we currently maintain.
- **Subtracts**: yes, by construction. This entry only ever proposes removals; if a run finds nothing upstream, it stays open and costs one scan.
- **Status**: open — the convergence is real and already partly upstream, so this is a waiting game with a known finish line, not speculation.
  - ✅ **Already on upstream main:** `strands/models/_openai_cache.py::apply_cache_config` maps `CacheConfig.cache_key` → `prompt_cache_key` for OpenAI models. That is our `build_prompt_cache_key()`, upstream. **Not in our pinned 1.51.0** — adopt on the next bump.
  - ⏳ `cache_write_tokens` mapping — [harness-sdk#4193](https://github.com/strands-agents/harness-sdk/pull/4193) is **ours**, **merged 2026-09-25** (after `python/v1.57.1`). The first release that contains it, plus a bump, deletes half of `usage_normalization.py`.
  - ⚠️ Disjoint-`Usage` contract — **will not come from upstream.** [#3546](https://github.com/strands-agents/harness-sdk/issues/3546) is closing via #4617, and its successor [#4618](https://github.com/strands-agents/harness-sdk/issues/4618) standardizes on the *inclusive* (subset) convention for every provider, Bedrock included. The OpenAI half of the shim does not retire. Instead, Bedrock would gain the same subtraction. See the [2026-09-25] #4618 entry.
  - ❌ No upstream equivalent for explicit breakpoints — `apply_cache_config` emits no `prompt_cache_breakpoint`. Ours is OFF by default and stays off.
  - ⚠️ `apply_cache_config` maps ttl → `prompt_cache_retention` (`in_memory`/`24h`), **not** GPT-5.6's `prompt_cache_options.ttl: "30m"`. Not yet the same concept as our `cache_ttl_seconds_for()`; don't conflate them.
- **Scope is all cacheable families, not just GPT.** Anthropic, OpenAI, and any newly cacheable Bedrock model. For each new one, confirm *which API surface* serves caching before assuming it works — GPT-5.6 caches **only** over the Responses API and not at all over Converse, and that distinction was worth an entire transport.
- ⚠️ **Never adopt an upstream caching default on inspection alone.** This stack shipped one caching change whose premise was wrong and measured **57% more expensive** live (#954 → reverted by #956). `backend/scripts/probe_gpt56_cache_rates.py --mode both --grow-history` is the gate: beat the current arm, measured, before switching.

### [2026-09-04] Migrate the MCP Apps host off `initialize` to `server/discover` — FastMCP 4.0 made it real
- **Source**: research/2026-09-04.md ▸ Top 5 #2 — https://modelcontextprotocol.io/specification/2026-07-28/changelog (SEP-2567/2575) + https://github.com/jlowin/fastmcp/releases (4.0.0, 2026-08-31) + Strands 1.53.0 MCP-client changes. **Supersedes and upgrades the [2026-08-14] entry of the same name** — merge them at review.
- **Surface**: backend — `integrations/mcp_apps.py` (the `ClientSession` symbol patch at lines 23–32; the `serverInfo` capture at line 673), `external_mcp_client.py`, `gateway_mcp_client.py`, the mcp-sandbox proxy origin, and the OAuth pre-flight path (PR #872)
- **Effort × Impact**: M–H × H
- **Subtracts**: yes — the monkeypatch on `strands.tools.mcp.mcp_client.ClientSession`, taken *because* the SDK offered no hook, on a class Strands is actively changing (1.53 added MCP OAuth over HTTP), to participate in a handshake the spec is retiring. Three independent reasons it breaks, none of which we control.
- **Unlocks**:
  - **Sessionless transport** removes the fresh-MCP-session-per-call cost behind the MCP Apps proxy-call 504 — our Lambda servers fake this today with `stateless_http=True`, and FastMCP 4.0 makes it a first-class protocol path *with* per-user state (SEP-2567 `UserSession`/`SessionId`).
  - **A pre-flight that doesn't 401** — `server/discover` reads capabilities *before* `tools/list`, the exact call whose 401 permanently dropped a tool until PR #872 worked around it three wrappers down.
  - **SEP-2549 cache hints** (directly on-thesis for tool-listing token cost) and **SEP-2243 routable headers** (`Mcp-Method`/`Mcp-Name`, for AgentCore Gateway target routing) become reachable.
- **Status**: open — **what changed this week is that the servers shipped it.** The 2026-08-14 entry was queued off the spec alone; FastMCP 4.0.0 (2026-08-31, breaking) is what our Lambda-backed MCP servers actually run on, so this stopped being a docs migration. ⚠️ Two gates before estimating: does AgentCore Gateway speak `server/discover` at all, and does Strands' MCP client expose it? Both answerable in an afternoon. ⚠️ Also: the spec details came from **search summaries, not a first-hand changelog read** — verify first. Note we *do* currently negotiate the Apps extension (verified: `mcp_apps.py` advertises `capabilities.extensions["io.modelcontextprotocol/ui"]` on every outbound `initialize`) — the open question is what that negotiation hangs on once there is no `initialize`.

### [2026-08-28] Port the reference repo's context-overflow hardening
- **Source**: research/2026-08-28.md ▸ Top 5 #5 — https://github.com/aws-samples/sample-strands-agent-with-agentcore/pull/260 (`fix(agent): harden context overflow recovery`, 2026-08-18)
- **Surface**: backend (`agents/main_agent/session/turn_based_session_manager.py:1176-1230` — `_truncate_tool_contents` and its `protected_indices` skip; the invocation path where an AgentCore 424 is currently the only symptom; `tests/agents/main_agent/session/test_compaction_stability.py`)
- **Effort × Impact**: M × M–H
- **Subtracts**: partial — replaces an unbounded protected-window path with a content-keyed cap, and an opaque 424 with a typed error. No new abstraction, no new dependency
- **Unlocks**: recoverable context overflow instead of a generic AgentCore 424 (which, per our own reference note, means only "the container returned some non-2xx")
- **Status**: open — **we verified we have the exact hole they patched.** `turn_based_session_manager.py:1202-1203` does a bare `if msg_idx in protected_indices: continue`, so protected recent messages get **no cap at all** — one base64-laden tool result inside the protected window can exceed the context limit with no recovery. And `grep -rn "ContextWindowOverflow" backend/src/` returns **zero hits**. Two halves: (1) a much larger absolute ceiling that applies **even to protected turns** (their number is 100,000 chars) plus base64-envelope stripping that swaps inline payloads for metadata; (2) pattern-match the Bedrock overflow strings (`context_length_exceeded`, "prompt is too long", "maximum context length") and raise something nameable. ⚠️ **Cache caveat, load-bearing**: the cap must be **deterministic on content** (length + base64 detection), never on "how full is the window right now" — a cap that fires only near the limit would rewrite already-cached history bytes and turn a correctness fix into a cache-write cost bug. Their implementation is content-keyed so it ports safely. Do the cap first; review the offset-reconciliation half against `test_compaction_stability.py` before porting it. Related: `bedrock-agentcore` #646 (a document-bearing tool result 413s `CreateEvent` and hard-kills the turn) is the same payload-size family and worth checking in the same pass.

### [2026-08-14] Attack the W5 memory bill — self-managed LTM strategies + model Runtime Instances
- **Source**: research/2026-08-14.md ▸ Top 5 #3 — https://aws.amazon.com/bedrock/agentcore/pricing/ (built-in long-term strategies **$0.75/1,000 records/month** vs override/self-managed **$0.25/1,000**) + Runtime **Instances** GA (EC2 + 12% fee, **Savings Plans / ODCR eligible**, 14-day sessions) — https://aws.amazon.com/about-aws/whats-new/2026/08/aws-bedrock-agentcore-runtime-instances-generally-available/. **Verified internally**: `infrastructure/lib/constructs/agentcore/memory-construct.ts:77` configures all three built-in strategies.
- **Surface**: infrastructure / backend (`memory-construct.ts` `memoryStrategies` array + `eventExpiryDuration: 90`; `inference-agentcore-construct.ts` compute type + memory allocation; `apis/app_api/memory/routes.py` `/facts/` `/preferences/` `/summaries/` readers)
- **Effort × Impact**: M × H
- **Subtracts**: yes (track 1) — a **3× per-record price cut** on a line item we're paying the premium tier for by default, with no deliberate decision behind it
- **Unlocks**: Savings-Plans/ODCR-covered agent compute — the first commitment-discount lever AgentCore has ever offered — and 14-day persistent sessions, which changes the idle-reaper calculus (#827)
- **Status**: open — **the named W5 gap, and the first week the ecosystem handed us a real lever on it.** Split into two tracks and ship track 1's *measurement* first: (1) determine per-strategy record volume and whether each is *read* often enough to justify 3× the self-managed rate; (2) model Instances against real dev/prod session-concurrency — Instances favour many concurrent short sessions sharing an agent, penalize spiky low-utilization. ⚠️ **AWS's own Instances HN post drew 1 point / 0 comments — zero independent validation.** Model it against our numbers; do not adopt on the pitch.

### [2026-08-14] Run the Anthropic `cost_optimization` cookbook as an audit against our own contract
- **Source**: research/2026-08-14.md ▸ Top 5 #4 — https://github.com/anthropics/claude-cookbooks/blob/main/cost_optimization/cost_optimization.ipynb (2026-08-12), seven measured strategies + a `usage_cost()` helper. Reinforced by opencode v1.18.17 (turn-aligned compaction) and v1.18.14 (retry cap with jitter).
- **Surface**: backend (`core/model_config.py` cache-point placement + `CacheConfig(strategy="auto")` at L389; `session/turn_based_session_manager.py` truncation anchor + repeated-compaction path; `session/compaction_models.py` `cache_ttl_seconds`; system-prompt assembly)
- **Effort × Impact**: L × M–H
- **Subtracts**: yes — every item is "find waste and delete it"; no new abstraction, no new dependency
- **Status**: open — **(2) layered mixed-TTL is now BUILT behind a flag (2026-09-16, compaction PR-5: `AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL=1h`, default off; gate = `scripts/probe_static_prefix_ttl.py` + a dev week of cost rows, which bill the 1h premium honestly). (3) repeated-compaction audit answered by the compaction stack (#1125→#1131: hysteresis, bounded summary, paid-when-free apply). (1) and (4) still open. Original: **highest confidence-per-hour item in the scan.** Four checks: (1) **byte-stable prefix** — grep system-prompt assembly for time/random/env-derived values (the cookbook measured a **44% swing from one `datetime.now()`**; this also tests whether we're *reading* `systemPromptHash`); (2) **layered mixed-TTL breakpoints** — 54% cheaper upstream; ✅ **the "blocked by Strands #3758" caveat is STRUCK as of 2026-08-28** — the Python-side fix shipped in **1.53.0 via #3858**, so the technique becomes available on the [2026-08-28] Strands 1.51 → 1.54 bump. Sequence it *behind* that bump, since #3681 changes the cache-point placement this would tune; (3) **repeated-compaction audit** — does pass 2 preserve tool pairing and avoid re-writing the prefix? (our death-spiral incident says this is where the money went); (4) **retry cap with jitter** — an uncapped retry on a 424/throttle re-writes the whole prefix per attempt.

### [2026-08-14] Guard against `bedrock-agentcore` #564 — the one failure class the 1.21.0 bump did NOT close
- **Source**: research/2026-08-14.md ▸ Community + GitHub issues; the carried-forward residue of the four now-resolved `bedrock-agentcore` bump entries — https://github.com/aws/bedrock-agentcore-sdk-python/issues/564 (**still open**; #482 and #571 closed, #564 did not)
- **Surface**: backend (`agents/main_agent/session/turn_based_session_manager.py` restore path; `AgentCoreMemorySessionManager` `read_agent`/`read_session` marker-event lookup)
- **Effort × Impact**: M × M–H
- **Subtracts**: no — a local guard against an upstream gap; delete it if/when #564 is fixed upstream
- **Status**: open — **the bump's value was real but incomplete; this is what's left.** Metadata-filtered `ListEvents` transiently misses marker events, so the manager treats the turn as a **new session** and skips history restoration *even though the data exists in the unfiltered view*. Cost impact precedes correctness impact: a false "new session" both loses context **and** re-writes the entire cacheable prefix at the cache-write premium. Related upstream risks worth checking in the same pass: **#621** (`filter_restored_tool_context` incompatible with extended thinking — same restore path) and **#629** (TracerProvider never flushed before microVM freeze, so end-of-invocation spans are dropped — which means our own cost telemetry under-reports the final turn of every session).

### [2026-07-24] Multi-provider prompt-caching audit — now doubly-motivated by GPT-5.6 explicit-breakpoint caching
- **Source**: research/2026-07-24.md ▸ Top 5 #3 — internal issue #642; Strands #3144 (`strategy="auto"` never caches system prompt); **new**: GPT-5.6 on Mantle uses explicit cache breakpoints at a 90% discount
- **Surface**: backend (`to_bedrock_config` cache-point injection; Mantle Responses builder `build_mantle_model`/`_create_mantle_model` — now the load-bearing case; the PR #697 `cacheStatus`+fingerprint observability that now *measures* this)
- **Effort × Impact**: L–M × M–H
- **Subtracts**: yes — consolidates per-provider cache logic; kills a silent full-input-token cost regression if a Mantle/OpenAI path caches nothing
- **Unlocks**: captures GPT-5.6's 90% cached-input discount instead of leaving it on the table
- **Status**: open — SUPERSEDES the [2026-07-17] caching-audit item (adds the GPT-5.6 explicit-breakpoint motivation). Instrument `cache_read`/`cache_write` per provider (1.9.0 observability surfaces them); wire explicit breakpoints on the Mantle leg; confirm the Bedrock manual cache-point still engages post-1.48; do NOT switch to `strategy="auto"`. Coupled to the GPT-5.6 item above.

### [2026-07-19] Track harness-sdk#3348 (rolling pair of message cachePoints) — local workaround gated on dashboard evidence
- **Source**: Phil-initiated (PR #697 follow-up) — https://github.com/strands-agents/harness-sdk/issues/3348 (filed by philmerrell, open, no maintainer response yet); prod session aecd387d (18-way parallel tool fan-out → cacheRead=0 / cacheWrite=134k mid-turn, the ~20-block Anthropic lookback miss mode documented in `model_config.py:366`)
- **Surface**: backend (`agents/main_agent/core/model_config.py` 3-cachePoint budget). If built locally: strands 1.48's `_inject_cache_point` **strips any pre-existing message-level cachePoints**, so a rolling pair requires dropping `CacheConfig(strategy="auto")` and hand-placing both points via a hook — the 4th Bedrock cachePoint slot is free. Position tests in `tests/agents/main_agent/core/test_bedrock_cache_points.py` are the safety net.
- **Effort × Impact**: (track) free × M; (local workaround) M × M — but high regression risk in the highest cost-of-regression area
- **Subtracts**: no — upstream-native fix preferred; a local workaround would later be deleted in favor of it
- **Status**: open — check #3348 each scan. Do NOT build the local workaround until the `AvoidableMiss`/`WastedUsd` dashboard (PR #697 follow-up, in flight) shows the fan-out miss mode fires often enough to earn the risk.

### [2026-07-17] Adopt Strands `Limits` on the unattended Scheduled Runs / headless lane
- **Source**: research/2026-07-17.md ▸ Top 5 #3 — convergent harness rail (Claude Code 2.1.212 spawn cap + opencode 1.18.2 `subagent_depth`); Strands `Limits` now available (we're on 1.47).
- **Surface**: backend (headless/scheduled path `apis/shared/harness/run_agent_headless` per [2026-07-06] managed-Harness spike + agent-loop per-invocation config)
- **Effort × Impact**: L–M × M
- **Subtracts**: yes — retires any hand-rolled `max_turns` guard on the headless lane (library-native)
- **Unlocks**: first-class per-invocation cost/turn cap on the highest-blast-radius lane (a runaway loop there burns quota unattended) — the capability the [2026-07-03] Strands bump listed but that still needs wiring now the bump landed
- **Status**: open — scope to the scheduled/headless lane first; dovetails with the queued quota-cooldown work.
- **Status 2026-11-14**: still unbuilt. Since 1.63 (harness-sdk#5288) `Agent(limits=…)` bounds the whole request, including nested agents, Graph/Swarm and aux calls, and `result.invocation_context.usage` covers it. Build it on `InvocationContext` before handoffs or consults add nested agents. `structured_output_attempts` is a new key (#4926). See `scoping/strands-1-55-to-1-63-adoption-audit.md` ▸ #4.

### [2026-07-17] Harden the SPA SSE parser (unterminated-frame + line-ending handling)
- **Source**: research/2026-07-17.md ▸ Top 5 #4 — assistant-stream@0.3.26 (Jul 16, spec-complete SSE decoder) — https://github.com/Yonom/assistant-ui/releases — reinforced by the 1.6.0 SSE/restore bug cluster (#653 tab-switch duplicate invocation, tool-pairing repair, single-flight lease)
- **Surface**: frontend (SPA SSE parser service — the one allowlisting `session_title` past Completed-state gating; keyed per-session)
- **Effort × Impact**: L–M × M
- **Subtracts**: yes — replaces ad-hoc frame handling with a spec-complete decode pass
- **Status**: open — pattern-only (implement in Angular signals, do NOT add the React dep): discard unterminated/partial frames + tighten line-endings on the interrupt-resume + tab-switch paths just stabilized. Defensive, lands on exactly the surface 1.6.0 hardened.

### [2026-07-17] Durable curl fix — stop pinning curl to an upstream version in the Dockerfiles
- **Source**: research/2026-07-17.md ▸ Top 5 #5 — internal friction (Nightly + Backend Deploy broke Jul 11–13 on `curl=8.14.1-2+deb13u3` "version not found"); partially fixed by floating to `deb13u*` (commit `74cd7b0a`, 1.5.0)
- **Surface**: infra/CI (`backend/Dockerfile.app-api` + `Dockerfile.inference-api` line 42 `apt-get install curl=...`; check `scheduled-runs`/`kb-sync`)
- **Effort × Impact**: L × M–H
- **Subtracts**: yes — removes a recurring deploy-breaker class; the `deb13u*` wildcard only defers the next break to a Debian series/base-image bump
- **Status**: open — **DOWN-RANKED 2026-08-14: correctness debt, not active breakage.** The `deb13u*` wildcard has held all window (Backend Deploy + Nightly green Aug 3–14), so the urgency claim in the original entry no longer applies. The fix is unchanged and still right: replace the version-pinned curl with unpinned (latest security patch) or the base image's `curl-minimal` (as the Lambda images already do). The pin was never a supply-chain control — it's a HEALTHCHECK runtime probe. The wildcard only defers the next break to a Debian series / base-image bump.

### [2026-08-14] Adopt the Strands capabilities the 1.51 bump made available but did not wire
- **Source**: research/2026-08-14.md ▸ queue-hygiene cleanup — the split-out residue of the [2026-07-10] "Strands 1.40 → 1.47" entry, whose *bump* half shipped (now pinned **1.51.0** via #857). Capability refs: `continue_on_error` MCP resilience (#3101), optional hook ordering (#2559), `cache_tools_ttl`, `context_manager="auto"` — https://github.com/strands-agents/sdk-python/releases
- **Surface**: backend (`agents/main_agent/` hooks + `to_bedrock_config` + compaction; `FilteredMCPClient`/gateway targets; `CountTokensBedrockModel`)
- **Effort × Impact**: M × M–H
- **Subtracts**: candidate — hand-rolled MCP-abort handling (`continue_on_error`) and custom cache-point plumbing (`cache_tools_ttl`) are both library-native replacements
- **Unlocks**: a flaky external/Gateway MCP server no longer aborts the turn (load-bearing — Scheduled Runs use external tools unattended); deterministic hook ordering, the enabler for the tool-approval fix
- **Status**: open — **the bump is DONE; this is only the un-adopted capability list.** `Limits` on the headless lane is tracked separately at [2026-07-17]. ⚠️ `context_manager="auto"` is **barred as a bare swap** by decisions.md 2026-05-18 — our compaction additionally does tool-content truncation, LTM summary retrieval, and DynamoDB checkpoint persistence, and drives the `compaction` SSE event; only a migration design covering all four is in scope. Also re-check `cache_tools_ttl` against Strands **#3758** (per-section TTLs can emit a checkpoint order Bedrock rejects on every request) before wiring it.

### [2026-07-10] Tool-approval policy layer + signed approvals (Vercel AI SDK) — evolve the queued approval item
- **Source**: research/2026-07-10.md ▸ Top 5 #4 — Vercel AI SDK tool-approvals (https://ai-sdk.dev/docs/agents/tool-approvals). Builds on the [2026-07-03] tool-approval item.
- **Surface**: frontend + backend (tool-approval `BeforeToolCall` hook in `apis/shared`, `tool_use`/`tool_result` SSE contract, frontend tool-call card + signal store; reuses `beginContinuationStreaming`)
- **Effort × Impact**: M × M
- **Subtracts**: yes — replaces ad-hoc synthetic-error approval handling with explicit approve/deny/user-approval lifecycle states
- **Unlocks**: server-side **policy layer** deciding auto-approve vs prompt via per-tool input-inspecting functions (gate on the tool's args, not just identity); cryptographically-signed, tamper-proof approval history; closes the "approval hook can't see through the tool-fold" hole (pairs with the Strands hook-ordering bump)
- **Status**: open — **fold into the queued [2026-07-03] tool-approval item** rather than run a separate track; sequence after the Strands hook-ordering bump lands. The new-this-week piece is the policy layer + integrity check, beyond last week's basic human-in-the-loop.

### [2026-07-06] Spike: managed AgentCore Harness as the headless/scheduled run engine — ✅ SPIKE + Q2 LIVE PROBE COMPLETE, recommend Ship (headless-only, GO-with-boundary)
- **Source**: `scoping/2026-07-06-managed-harness-build-vs-adopt.md` (brief) + `scoping/2026-07-06-managed-harness-spike-findings.md` (**findings — 3 gating questions answered**). Surfaced while dogfooding scheduled runs (Phil asked whether we use the AWS Harness feature; we use the lower-level Runtime). AWS **managed Harness** is now GA.
- **Surface**: backend (`apis/shared/harness/run_agent_headless` — swap the Runtime `/invocations` target for an `InvokeHarness` endpoint on the headless lane only; swap `sse.py` accumulator for a Converse-stream one → same `RunResult`) + infra (a managed-Harness resource + OAuth-inbound JWT authorizer — a 1:1 port of our existing Runtime `customJwtAuthorizer`, `inference-agentcore-construct.ts:275`). Interactive `inference-api` untouched.
- **Effort × Impact**: M (spike) × H
- **Subtracts**: potentially large — managed memory (fixes AgentCore-Memory-write-only-in-cloud → F5), immutable versions + named endpoints (retires the ECR-tag/`update-function-code` fragility that bit the scheduled-runs deploy), auto observability, `InvokeHarness` Step Functions composition, execution limits/truncation — all as config on the proactive lane.
- **Unlocks**: managed long-term memory + ops maturity for proactive/scheduled agents without touching interactive chat; `export harness` keeps lock-in low.
- **Status**: open — **spike complete, all three gating questions CLEAR for the headless lane; recommend Ship a narrowly-scoped `InvokeHarness` probe.** Full replace remains a non-starter (managed Harness has `Hooks ❌`, `Choice of framework ❌`, no MCP Apps UI, not our SSE contract — interactive differentiation lives there); scope is headless-only. Answers: **(Q1) RBAC→`allowedTools` = qualified YES** — `allowedTools` is per-invoke-settable + globs cover our id shapes, and we already snapshot the RBAC-narrowed set statically at the app-api boundary (`schedules/routes.py:75`), so id→glob is mechanical; Cedar-on-Gateway covers arg-level gating. Non-membership gates relocate (quota/cost → dispatcher pre-gate + post rollup; tool-approval → exclude on headless; OAuth-consent → Identity outbound). **(Q2) per-user tokens = YES on mechanism** (OAuth-inbound `customJWTAuthorizer` = our authorizer; owner-minted token threads identity; Gateway `outboundAuth.oauth` = our `get_token_for_user` `USER_FEDERATION` exchange; **SigV4 canNOT do per-user identity** so must be OAuth-inbound) — **one residual needing a live probe: the `customParameters` vault-key gotcha**, since Gateway config performs the exchange and we lose call-site control of `customParameters`. **(Q3) lose MCP Apps + SSE = YES** — both are interactive affordances a scheduled run has no live consumer for; SPA loads the delivered session, not the harness stream. **Next action (Ship):** a scoped `InvokeHarness` prototype whose only job is to close the Q2 `customParameters` residual (one Gateway OAuth tool, one `customParameters`-sensitive provider, owner-minted Bearer, confirm the vaulted token resolves + a *missing* token fails legibly for `paused_reauth`). If it clears, adopt on the proactive lane behind a flag. Newly GA → still verify pricing/quotas in the probe. **→ Q2 PROBE RUN LIVE (dev-ai, 2026-07-06) = GO-with-boundary** (details in findings doc "Q2 probe result"): confirmed live that (a) `CreateHarness` accepts our exact `customJWTAuthorizer` (1:1 port, harness READY); (b) `outboundAuth.oauth.customParameters` is honored — persisted verbatim on `GetHarness` (2-key & 3-key maps) → **we can pin the same params the consent used**; (c) OAuth-inbound works (owner-minted Cognito Bearer → HTTP 200, ran as owner); (d) the exchange calls the **same `GetResourceOauth2Token`** our `get_token_for_user` uses; (e) a failed exchange surfaces **legibly** as a typed `runtimeClientError` stream event → maps to `paused_reauth`. **Boundary (new, blocking a clean positive):** the managed **Gateway** 3LO exchange fails with `ValidationException: You must provide a ResourceOauth2ReturnUrl` and does **not** source that URL from `defaultReturnUrl` (per-invoke or create-time), the `OAuth2CallbackUrl` header, **or** `UpdateWorkloadIdentity` `AllowedResourceOauth2ReturnUrl` — so a clean positive resolution couldn't be observed; cross-workload token visibility (platform-workload vs harness-workload) also unreached. **Decision:** Ship headless adoption, but keep `customParameters`-sensitive / all 3LO connectors on our own `get_token_for_user` (F1-proven) rather than the Harness-managed Gateway exchange until AWS's return-URL wiring is resolved (support ticket / re-probe). Pricing: no separate harness charge; **managed memory is on by default** (extra Memory cost per harness). Probe harness torn down; no new IAM/gateway-target footprint.

### [2026-07-06] Watchlist: Bedrock Mantle endpoint — Claude-on-Mantle Strands provider gap + capability parity
- **Source**: Phil-initiated kaizen focus — scope a migration from the `bedrock-runtime` (Converse) endpoint to the new `bedrock-mantle` endpoint ([AWS endpoints doc](https://docs.aws.amazon.com/bedrock/latest/userguide/endpoints.html); [Opus 4.8 model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-opus-4-8.html)). Strategic driver: align with where Bedrock is heading (new capability lands Mantle-first), not near-term need.
- **Surface**: backend — `agents/main_agent/core/agent_factory.py` (`_create_mantle_model` today is a Strands `OpenAIModel` → Chat Completions; a Claude-on-Mantle path needs an Anthropic-Messages provider, which Opus 4.8's Mantle surface is limited to), `core/model_config.py` (`ModelProvider.MANTLE` already defined), `core/bedrock_count_tokens.py` (`CountTokensBedrockModel` — bedrock-runtime-only), plus the 3 direct-Converse bypasses (`inference_api/chat/converse_routes.py`, Nova title gen `chat/service.py:355`, Titan embeddings `shared/embeddings/bedrock_embeddings.py` via `invoke_model`).
- **Effort × Impact**: (Claude-on-Mantle) M–H × L-now — high cost, low near-term value. (Non-Claude Mantle lane) L–M × M — finish the already-scaffolded OpenAI-compatible path.
- **Subtracts**: no (watchlist). If/when acted on, the non-Claude lane makes `ModelProvider.MANTLE`/`_create_mantle_model()` a first-class peer instead of dark scaffolding.
- **Unlocks**: Mantle-first capability gradient (Responses API, server-side tool use, async/long-running, Projects/Workspaces) once Claude parity lands; a uniform OpenAI-compatible lane for non-Claude models inside Bedrock without a second vendor SDK.
- **Status**: open — **strategic/future-proofing, not urgent; recommend Defer (watchlist) + a small non-Claude-lane spike.** Corrected findings: (1) `bedrock-runtime` is "fully supported," no EOL signal — Mantle recommendation is greenfield-onboarding language, but the capability gradient toward Mantle is real. (2) **The "persisted Converse wire shape = multi-model lock-in" concern does NOT hold** — verified `strands/types/content.py:78` `ContentBlock` (`toolUse`/`toolResult`/`reasoningContent`) IS Strands' provider-neutral canonical shape; every Strands provider round-trips it to/from Anthropic Messages / OpenAI Chat Completions. AgentCore Memory abstracts *persistence*; Strands abstracts *multi-model shape*. Switching a provider's endpoint changes Strands `format_request` internals, **not** our persistence schema or `_convert_content_block`. No schema-decoupling PR needed. (3) The real bedrock-runtime ties are narrow: the 3 direct-Converse bypasses, `CountTokens` (no Mantle equal — powers context-attribution + compaction), and cross-region profiles (`us.*`/`global.*`, Mantle-absent). (4) **Do NOT migrate the Claude chat path to Mantle yet**: Opus 4.8 on Mantle is Messages-API-only (Chat Completions/Responses = No), so Mantle's headline built-ins don't apply to our primary model; Mantle also lacks cross-region inference, native `CountTokens`, structured outputs, and **Guardrails** (runtime-only — see [2026-06-19] Guardrails item, which this reinforces). Pricing identical; Mantle default TPM not a win (`20M in/4M out` vs runtime `30M`). **Reopen trigger:** a Strands Anthropic-Messages-on-Mantle provider ships **AND** cross-region + native token counting reach Claude-on-Mantle. Interim, low-risk value = finishing the non-Claude OpenAI-compatible lane already scaffolded in `_create_mantle_model()`.

### [2026-07-03] Tool-approval as first-class SSE/part state + tool_result source provenance
- **Source**: research/2026-07-03.md ▸ Top 5 #4 — assistant-ui `eve@0.0.2` (https://github.com/Yonom/assistant-ui/releases); Vercel AI SDK human-in-the-loop (https://ai-sdk.dev/cookbook/next/human-in-the-loop); NN/g State of UX 2026 (https://www.nngroup.com/articles/state-of-ux-2026/).
- **Surface**: frontend + backend (tool-approval BeforeToolCall hook, `tool_use`/`tool_result` SSE contract, frontend tool-call card + signal store; reuses `beginContinuationStreaming`)
- **Effort × Impact**: M × M
- **Subtracts**: yes — replaces ad-hoc synthetic-error approval handling with explicit approve/deny/denied states on the tool-use SSE pair
- **Unlocks**: closes the known "approval hook can't see through the tool-fold" hole (pairs with the Strands hook-ordering bump); "data sources used" provenance on `tool_result` cards (we already carry `serverName`/`icon` on `ui_resource`) — a top NN/g trust driver
- **Status**: open — auto-resume once all approvals in a turn resolve (the multi-tool piece worth stealing from the AI SDK).

### [2026-05-29] Sync-in-async defensive sweep (anchored by web-crawler DoS #399)
- **Source**: research/2026-05-29.md ▸ Top 5 #5 — internal issue #399 (web-crawler DoS, May 28); same class as AgentCore SDK #482
- **Surface**: backend (web-sources crawler immediate fix, then a sweep of sync-in-async call sites across `inference-api` / `app-api`)
- **Effort × Impact**: M × M-H
- **Subtracts**: no — defensive; protects the shared event loop from being wedged by one user's request
- **Status**: open — #399 already filed; kaizen value is the broader class-of-bug sweep (pairs with the queued SDK #482 guard)
- **Status 2026-10-19 (queue cleanup)**: the anchor is fixed. #399 closed as completed 2026-09-23 via #1252 (crawl concurrency guard, extraction and DynamoDB calls moved off the event loop). Only the broader sweep remains, and it has had no pick in five months: a decline candidate for the next review.

### [2026-05-10] Named A2A agent participants in the chat UI
- **Source**: research/2026-05-10.md ▸ Agentic UI/UX ▸ Linear Agent pattern. Reinforced by research/2026-05-15.md Linear Code Intelligence 5× usage-growth datapoint.
- **Surface**: frontend (extend message model with `agent_identity`, distinct avatar/name/styling)
- **Effort × Impact**: L-M × M
- **Subtracts**: no — additive but pattern-validated across Linear/ChatGPT/Cursor
- **Status**: open — deferred 4 weeks in reviews/2026-05-15.md (revisit 2026-06-12). Earns its keep when an A2A construct lands.

## Resolved

### [2026-12-18] Strands bump to 1.70.0: rewrite two retry tests, decide #6959, delete the GPT developer-message shim → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: #2903 merged 2026-12-20, in prod with 1.46.0. Media-limit errors stay a `stream_error` and history is untouched. The GPT developer-message shim was **kept**: upstream's version never runs on our model class, and switching would re-write live GPT prefixes. Still owed: the `ModelProxy` A/B benchmark.
- **Reviewed in**: reviews/2026-12-18.md ▸ Strands slot (Ship)
- **Source**: research/2026-12-18.md ▸ Top 5 #1; scoping/strands-1-70-0-readout.md; https://github.com/strands-agents/harness-sdk/releases/tag/python/v1.70.0

### [2026-12-18] Pass `shared_boto_session()` to app-api's four `AgentCoreMemorySessionManager` constructions (AgentCore SDK #785) → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: #2894 merged 2026-12-20, in prod with 1.46.0. It also scoped the fork/share `create_event` override to its own manager, which the shared client would otherwise have leaked to every later write.
- **Reviewed in**: reviews/2026-12-18.md ▸ #2 (Ship)
- **Source**: research/2026-12-18.md ▸ Top 5 #2; https://github.com/aws/bedrock-agentcore-sdk-python/issues/785

### [2026-12-18] Tag Bedrock calls with `request_metadata` and reconcile the `C#` ledger with AWS Cost Categories → RESOLVED — **ANSWERED**
- **Decision**: don't build it now.
- **Reasoning**: The docs check (#2905, `scoping/bedrock-request-metadata.md`) found request metadata reaches only model invocation logs, never Cost Explorer or CUR, and this stack enables no invocation logging. What is left needs no code: compare one week per model with Cost Categories. Re-open only with a decision to turn invocation logging on.
- **Reviewed in**: reviews/2026-12-18.md ▸ #5 (Ship, docs check first)
- **Source**: research/2026-12-18.md ▸ Top 5 #4; Strands #2338 (in 1.70.0); https://aws.amazon.com/about-aws/whats-new/2026/12/aws-cost-categories-amazon-bedrock/

### [2026-12-18] Spec sync: multi-agent-patterns.md §3 (pinned version) → RESOLVED — **SUPERSEDED**
- **Decision**: superseded.
- **Reasoning**: Its text says 1.69.0; the pin is 1.70.0. Replaced by [2026-12-25] "§3, §4.2, §10 (use 1.70.0)".
- **Reviewed in**: reviews/2026-12-25.md
- **Source**: research/2026-12-18.md ▸ Spec sync row 1; `backend/pyproject.toml:77`; #2749 (`9a015fa43`)

### [2026-12-18] Spec sync: multi-agent-patterns.md §4.2 (pinned version) → RESOLVED — **SUPERSEDED**
- **Decision**: superseded.
- **Reasoning**: Its text says 1.69.0; the pin is 1.70.0. Replaced by [2026-12-25] "§3, §4.2, §10 (use 1.70.0)".
- **Reviewed in**: reviews/2026-12-25.md
- **Source**: research/2026-12-18.md ▸ Spec sync row 2; `backend/pyproject.toml:77`

### [2026-12-18] Spec sync: multi-agent-patterns.md §10 (staleness table pin row) → RESOLVED — **SUPERSEDED**
- **Decision**: superseded.
- **Reasoning**: Its text says 1.69.0; the pin is 1.70.0. Replaced by [2026-12-25] "§3, §4.2, §10 (use 1.70.0)".
- **Reviewed in**: reviews/2026-12-25.md
- **Source**: research/2026-12-18.md ▸ Spec sync row 3; `backend/pyproject.toml:77`

### [2026-11-27] Measure Strands' dynamic tool loading (stub mode) as the first arm of the cache-stable tool search note → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-18.md. The feature is TypeScript-only (correction of 2026-12-13), so there is nothing to measure. See decisions.md ▸ [2026-12-25].
- **Reviewed in**: reviews/2026-12-18.md ▸ Carried Over (announced default)
- **Source**: research/2026-11-27.md ▸ Top 5 #4; harness-sdk#5699 (python/v1.66.0); [2026-11-20] "Design note: cache-stable tool search"; opencode #66465

### [2026-11-27] Audit the per-turn text that isn't persisted for prefix drift ahead of the message cachePoint → RESOLVED — **ANSWERED**
- **Decision**: closed, no test built.
- **Reasoning**: The look reviews/2026-12-18.md ▸ #7 asked for was done by the 2026-12-25 efficiency review: once compaction, document and switch re-writes are set aside, waste with no recorded cause is $23.86 over 28 days (0.8% of spend), and only $1.52 of the Sonnet 5.5 partial misses has none.
- **Reviewed in**: reviews/2026-12-18.md ▸ #7 (close the audit if it finds nothing)
- **Source**: research/2026-11-27.md ▸ Top 5 #5; opencode #65788; PR #2498 ($55 `partial_miss` over 28 days)

### [2026-09-26] Verify native token counts for `global.*` models in production — after #1343 reaches `main` → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-18.md ▸ Carried Over (third unmarked cycle). **Not verified as done**: nobody recorded a prod check. The full steps are in this file's history at `5002585d9`.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: Phil-initiated, from #1343 and its dev validation.

### [2026-09-26] Chore: settle the production knowledge base the byte-counter repair left for review — after the import-reservation fix reaches `main` → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-18.md ▸ Carried Over (third unmarked cycle). **Not verified as done**: nobody recorded a prod check. If one knowledge base's byte counter is ever wrong, `backend/scripts/repair_managed_kb_byte_counters.py --settle-unexplained` is the fix. The full steps are in this file's history at `5002585d9`.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: the prod `--apply` of the entry below adopted 12 of 13 knowledge bases. The 13th reported `reservedBytes 1664866 is not explained by 3 unsettled complete document(s) of 2164701 bytes`. Its two settled documents are Google Drive imports. Before the fix, the ingestion consumer read an import's `sizeBytes` as a request-time reservation, but imports never make one. So it committed 499,835 bytes out of the …

### [2026-09-26] Chore: repair managed-KB byte counters in production — after #1347 and #1348 reach `main` → RESOLVED — **DECLINED**
- **Decision**: closed.
- **Reasoning**: Its prod `--apply` ran and adopted 12 of 13 knowledge bases (recorded in the settle entry above). The follow-up check was never recorded. Logged by the default announced in reviews/2026-12-18.md. The full steps are in this file's history at `5002585d9`.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: Phil-initiated, from the byte-cap accounting fix (#1347) and the reconciler read grant (#1348). A read-only look at production on 2026-09-25 found every promoted knowledge base (12) with `storedBytes=0` and its whole corpus still in `reservedBytes`. One of them also carries 9 unsettled legacy `failed` rows (about 12.4 MB). #1347 fixes the code but not the counters it already wrote. …

### [2026-09-25] Confirm the RAG documents bucket's lifecycle rule drains dev and lands in production (after #1336 reaches `main`) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-18.md ▸ Carried Over (third unmarked cycle). **Not verified as done**: nobody recorded a prod check. The full steps are in this file's history at `5002585d9`.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: Phil-initiated, from the dev validation of #1336. The documents bucket is versioned and had no lifecycle rules, so every delete the app makes in it (document cleanup, icon replace/remove, agent-delete icon cleanup, `cleanup_orphaned_agent_rows.py`) only wrote a delete marker. The deleted bytes stayed forever as noncurrent versions. #1336 adds one rule: noncurrent versions expire after 35 days (the …

### [2026-09-25] Verify the reconciler teardown guard in production — after #1322 reaches `main` → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-18.md ▸ Carried Over (third unmarked cycle). **Not verified as done**: nobody recorded a prod check. The full steps are in this file's history at `5002585d9`.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: Phil-initiated, from the dev validation of #1322. The daily KB reconciler could recreate a `KB#` record that a teardown had just removed (a ghost row holding only `vectorState`/`updatedAt`), and could mark a record in `migrationState=teardown` as `vectorState=missing`. #1322 guards every record-side write on the record existing and skips `teardown` records, listing them under `tearingDown` in the …

### [2026-12-11] Land #2643's nightly on `main` so the scheduled run stops calling the deleted deploy track (supersedes [2026-12-04] "Merge #2643") → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Release 1.42.0 (#2815) carried #2643 to `main`; the nightly has been green every night 12-12 → 12-18.
- **Reviewed in**: reviews/2026-12-11.md ▸ #1 (Ship)
- **Source**: research/2026-12-11.md ▸ Top 5 #1; nightly run of 12-11 (`scripts/nightly/clear-failed-stack.sh: No such file or directory`, exit 127); default branch is `main`; `origin/main:.github/workflows/nightly.yml:506,526` still call `nightly-deploy-pipeline.yml`

### [2026-12-11] Strands bump to 1.69.0: review and merge #2749 (supersedes [2026-12-04] "Strands bump to 1.69.0") → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: #2749 merged 2026-12-12; Gate 1's dev probe passed (#2839); in prod with 1.43.0.
- **Reviewed in**: reviews/2026-12-11.md ▸ Strands slot (Ship)
- **Source**: research/2026-12-11.md ▸ Top 5 #2; scoping/strands-1-69-0-readout.md; https://github.com/Boise-State-Development/agentcore-public-stack/pull/2749

### [2026-12-11] Rebase and merge #2754 (one line per feature flag in `CLAUDE.md`) → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Merged 2026-12-12. `CLAUDE.MD` is 90,827 bytes on `develop` (from 147,612).
- **Reviewed in**: reviews/2026-12-11.md ▸ #2 (Ship)
- **Source**: research/2026-12-11.md ▸ Top 5 #3; https://github.com/Boise-State-Development/agentcore-public-stack/pull/2754 (`CONFLICTING` since 12-08); `CLAUDE.MD` 147,612 bytes, 20 commits this week; carries [2026-12-04] "Move per-flag design prose out of `CLAUDE.md`"

### [2026-12-04] Re-price the online-evaluation spec (#2173) on AgentCore Evaluations' new prices → RESOLVED — **SUPERSEDED**
- **Decision**: superseded.
- **Reasoning**: Folded into [2026-12-18] "Settle the four month-old PRs: #2173, #2129, #2123, #2122"; #2173 untouched since 11-19.
- **Reviewed in**: reviews/2026-12-18.md ▸ #3
- **Source**: research/2026-12-04.md ▸ Top 5 #4; https://aws.amazon.com/about-aws/whats-new/2026/12/agentcore-agent-fleet-cost-visibility/; https://github.com/Boise-State-Development/agentcore-public-stack/pull/2173

### [2026-12-04] Spec sync: chief-of-staff-thread.md §9.4 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Already applied on disk by #2754 (research/2026-12-18.md ▸ Spec sync).
- **Reviewed in**: reviews/2026-12-18.md
- **Source**: research/2026-12-04.md ▸ Spec sync row 7; `apis/shared/handoff/store.py:273–285` (the row stays `open`; `runClaimedAt` is the guard)

### [2026-11-20] Spec sync: agent-handoffs-and-consults.md §2 phase table, row 0c (PR-0.5 SPA built) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 1; `dbd59f633`, `b498058e6` (#2180)

### [2026-11-20] Spec sync: agent-handoffs-and-consults.md §4.4 (no SPA note for PR-0.5) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 2; `dbd59f633`

### [2026-11-20] Spec sync: multi-agent-patterns.md §11.5 (workflow-runs spec accepted, step 1 built) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 3; #2189, #2195, #2193, #2194

### [2026-11-20] Spec sync: multi-agent-patterns.md §3 table, Workflow row (no longer "Not proposed") → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 4; `apis/shared/handoff/runs.py:1`, `feature_flags.py:880`

### [2026-11-20] Spec sync: multi-agent-patterns.md §10 staleness table (add a workflow-runs row) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 5

### [2026-11-20] Spec sync: multi-agent-patterns.md §4.2 (the default builder passes no hooks or plugins) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 6; https://github.com/strands-agents/harness-sdk/pull/6281

### [2026-11-20] Spec sync: workflow-runs.md §12 (the handoffs spec is edited per step) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-20.md ▸ Spec sync row 8; `c5a964d74`, `9c996b3ec`, `20bc03ae6`

### [2026-11-13] Curate Claude Fable 5.2 (Global-first, 0.025× cache read now double-sourced) → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: #2083 merged 2026-12-14: the row is curated disabled, with provider-review models marked and forced `tool_choice` guarded.
- **Reviewed in**: reviews/2026-12-18.md
- **Source**: research/2026-11-13.md ▸ Top 5 #2; https://www.anthropic.com/claude-fable-and-mythos-5-2; https://github.com/anthropics/claude-code/releases/tag/v2.1.321; https://github.com/pydantic/pydantic-ai/pull/13037

### [2026-11-13] Spec sync: agent-handoffs-and-consults.md header (Phase 0 built through PR-0.4a) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S1

### [2026-11-13] Spec sync: agent-handoffs-and-consults.md §3 (`resolve_turn_agent` is extracted) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S3

### [2026-11-13] Spec sync: agent-handoffs-and-consults.md §4.3 (send-back route as built) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S4

### [2026-11-13] Spec sync: agent-handoffs-and-consults.md §4.8 TTFT (one conditional UpdateItem per card, measured) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S5

### [2026-11-13] Spec sync: multi-agent-patterns.md §8 step 1 and staleness table (handoffs + deliveries built) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S6

### [2026-11-13] Spec sync: multi-agent-patterns.md §2 "Context between agents" (file references) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-13.md ▸ Spec sync S7

### [2026-11-06] Spec sync: multi-agent-patterns.md §3 (`strands-agents-tools` deprecated; tools moved to `strands.vended_tools`) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-06.md ▸ Spec sync row 2

### [2026-11-06] Spec sync: multi-agent-patterns.md §3 Workflow note (`workflow` folds into vended `graph`) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-11-06.md ▸ Spec sync row 3

### [2026-11-03] Spec sync: multi-agent-patterns.md §4 (Strands 1.63.0 request-wide Graph/Swarm limits, #5306) → RESOLVED — **SUPERSEDED**
- **Decision**: superseded.
- **Reasoning**: research/2026-12-18.md found the premise wrong (Python had no Graph/Swarm limits until 1.70.0, #5476). Superseded by [2026-12-18] Spec sync: multi-agent-patterns.md §4.2 (Strands 1.70.0 multi-agent changes).
- **Reviewed in**: reviews/2026-12-18.md ▸ Living Spec Sync
- **Source**: research/2026-11-03.md

### [2026-10-23] Spec sync: agent-handoffs-and-consults.md §4.2 step 1 (create response shape) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-23.md ▸ Spec sync

### [2026-10-23] Spec sync: agent-handoffs-and-consults.md §4.5 (excerpt tool line, displayText) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-23.md ▸ Spec sync

### [2026-10-16] Spec sync: multi-agent-patterns.md §6.1 (`Binding.kind` enum) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-16.md ▸ Spec sync row 1

### [2026-10-16] Spec sync: multi-agent-patterns.md §4 table ("Resolving the sub-agent") → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-16.md ▸ Spec sync row 2

### [2026-10-16] Spec sync: agent-handoffs-and-consults.md §3 (resolution order, step 8) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-16.md ▸ Spec sync row 3

### [2026-10-16] Spec sync: multi-agent-patterns.md §3 and agent-handoffs-and-consults.md §8.3 (interrupted tool re-runs from the top) → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-16.md ▸ Spec sync row 4

### [2026-10-16] Spec sync: agent-handoffs-and-consults.md §4.2 ("Inside a Shared Project") → RESOLVED — **DECLINED**
- **Decision**: declined.
- **Reasoning**: Logged by the default announced in reviews/2026-12-11.md (spec-sync question unmarked for five weeks): specs trail the code, and newer rows supersede most of these. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-18.md (announced default)
- **Source**: research/2026-10-16.md ▸ Spec sync row 5

### [2026-12-11] Pin that an MCP App only ever receives the model's own tool arguments → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Tests added in #2887 (merged 2026-12-17, `5dd37c772`): a replacing `BeforeToolCallEvent` hook changes the call and nothing the App receives (stream frames, `ui_tool_input_partial`, the `toolUse` block in history); a write into `event.tool_use` is shown to leak, so the check has teeth; no `ui://` in a model-facing spec or `toolConfig`. No relay fix was needed.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Top 5 #5; https://github.com/pydantic/pydantic-ai/releases/tag/v2.80.0 (GHSA-h696-j8vf-685g); https://github.com/PrefectHQ/fastmcp/releases/tag/v4.2.8; https://github.com/anomalyco/opencode/releases/tag/v2.5.1

### [2026-12-11] Spec sync: multi-agent-patterns.md header Related → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 1; `994d1443d`; `inference_api/chat/routes.py:5966`

### [2026-12-11] Spec sync: multi-agent-patterns.md §6 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 2; as above

### [2026-12-11] Spec sync: multi-agent-patterns.md §9 Q2 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 3; as above

### [2026-12-11] Spec sync: multi-agent-patterns.md §11.4 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 4; `24d92deb5`; `apis/shared/tools/read_only.py:38`

### [2026-12-11] Spec sync: agent-handoffs-and-consults.md §4.9 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first. The pin is now 1.69.0 (#2749), so the text says 1.69.0, re-checked: `SharedContext` at `swarm.py:130` and the "Shared knowledge from previous agents" input are unchanged.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 5; `backend/pyproject.toml:77` (1.65.0); `swarm.py:130` at 1.65.0

### [2026-12-11] Spec sync: chief-of-staff-thread.md §9.4 → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 6; `inference_api/chat/routes.py:1392` (`_attach_watch_write_gate`)

### [2026-12-11] Spec sync: workflow-designer.md header Status (supersedes [2026-12-04] row 8) → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 7; `3eea41e98`, `211b41654`, `3b558c3b0`, `19c6fc225`, `acf564f14` (#2785–#2789)

### [2026-12-11] Spec sync: personal-assistants.md Status → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first. PA.8d's readout script also shipped since (#2805), so the line says PA.8a–8d built and the week's readout in progress.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 8; `11c4a1e91`, `136e20db5`, `447a5d7c6`, `7f208ddc1`

### [2026-12-11] Spec sync: CLAUDE.md SSE table `agent_notice` → RESOLVED — **SHIPPED**
- **Decision**: shipped.
- **Reasoning**: Applied as proposed in the spec-sync PR of 2026-12-17, checked against `develop` first. #2754 merged first, so it went in on its own.
- **Reviewed in**: reviews/2026-12-11.md (Ship)
- **Source**: research/2026-12-11.md ▸ Spec sync row 9; `routes.py:5966,5977`

### [2026-12-04] Merge #2643: drop the nightly's ephemeral deploy track instead of sweeping its VPCs (supersedes [2026-11-27] "Get the nightly green") → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-11] "Land #2643's nightly on `main`".
- **Reasoning**: #2643 merged into `develop` 2026-12-08, but scheduled workflows run `main`'s `nightly.yml`, which still calls the deleted deploy track; the nightly has failed at `clear-failed-stack.sh: No such file or directory` since. research/2026-12-11.md asked to supersede it.
- **Reviewed in**: reviews/2026-12-11.md (outcome checked on disk)
- **Source**: research/2026-12-04.md ▸ Top 5 #1; nightly runs 11-23 → 12-04 (12 consecutive `CREATE_FAILED AWS::EC2::VPC`); https://github.com/Boise-State-Development/agentcore-public-stack/pull/2643
- **Surface**: CI + backend tests (`.github/workflows/nightly.yml`, new `weekly.yml`, deleted `nightly-deploy-pipeline.yml` and `scripts/nightly/*`, `test_held_bytes.py` and two coverage-only tests)
- **Effort × Impact**: L × H
- **Subtracts**: yes: the nightly ephemeral PlatformStack deploy and teardown, its scripts, the stub coverage baseline, three coverage-only test failures, and the recurring VPC cleanup. Last week's item becomes unnecessary
- **Unlocks**:
  - nightly evals publishing again (none since 11-23), for the efficiency review's quality pillar and the next release readout
- **Notes**: #2643 is open since 12-01 with 10 checks passing and no review. If the orphaned `nightly-develop-code-sandbox-vpc` VPCs stay in the dev account they still count against its quota; deleting them is an ops step that needs a human's go-ahead.
- **Status**: resolved 2026-12-11

### [2026-12-04] Strands bump to 1.69.0, with the GPT reasoning-replay probe and the Ergo media gate (supersedes [2026-11-27] "Strands bump to 1.67.0") → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-11] "Strands bump to 1.69.0: review and merge #2749".
- **Reasoning**: #2749 opened 2026-12-08 with the TTFT cost accepted and Gate 2 done; what's left is a review and Gate 1's post-deploy probe.
- **Reviewed in**: reviews/2026-12-11.md (outcome checked on disk)
- **Source**: research/2026-12-04.md ▸ Top 5 #3; scoping/strands-1-69-0-readout.md; scoping/strands-1-67-0-readout.md
- **Surface**: backend (`backend/pyproject.toml`, `uv.lock`, `apis/shared/models/bedrock_responses.py`, `mantle.py`, `agents/main_agent/core/model_config.py`)
- **Effort × Impact**: M × M
- **Subtracts**: yes: blank completed turns on an empty `tool_use` stop (#6218), a Stop that waits out a retry backoff (#6577), one model call after a Stop between rounds; later, `text_only_input.py` (#6585)
- **Unlocks**:
  - `searchResult` blocks with native citations for Web Search and KB retrievals (#6652)
  - GPT reasoning kept across tool rounds without server-side storage (#6604), if the probe says it pays
- **Notes**: two gates new since 1.67.0. (1) #6604: every stateless GPT Responses call gains `include: ["reasoning.encrypted_content"]` and replays reasoning; probe one GPT-6 and one GPT-5.6 tool turn on dev and price it on the `C#` rows, or clear `reasoning_provider` with a `model_info` override. (2) #6585: `ModelProxy` replaces media before our `history_projection` wrappers run, and Ergo is listed with `acceptedMimeTypes: []`; override it so Ergo's documents reach the text projection, with a `.docx` test. Plus a `providerData` restore test (#6608) and everything the 1.67.0 readout lists.
- **Status**: resolved 2026-12-11

### [2026-12-04] Move per-flag design prose out of `CLAUDE.md` into the specs and the docs-site flag page → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-11] "Rebase and merge #2754".
- **Reasoning**: #2754 opened 2026-12-08 and is `CONFLICTING`; what's left is the rebase.
- **Reviewed in**: reviews/2026-12-11.md (outcome checked on disk)
- **Source**: research/2026-12-04.md ▸ Top 5 #2; `CLAUDE.MD` 139,806 bytes (72,845 five weeks ago), 31 of 152 commits this week, one 60,169-character "Current in-development flags" line
- **Surface**: docs (`CLAUDE.MD` Feature Flags section; `docs-site/src/content/docs/configuration/feature-flags.md`; the specs each flag names)
- **Effort × Impact**: L–M × M
- **Subtracts**: yes: ~50–60 KB (≈15k tokens) from the file every coding session loads, and the merge conflicts on the repo's hottest line
- **Notes**: keep the flag rules and one line per flag (name, variable, services, default, spec link); move row shapes, invariants and measured numbers into the spec. Change the guidance so a PR adds a line, not a paragraph. Phil decides which turn-path invariants must stay always-loaded.
- **Status**: resolved 2026-12-11

### [2026-12-04] Spec sync: workflow-designer.md header Status → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-11] "Spec sync: workflow-designer.md header Status", which carries this row's text plus #2785–#2789.
- **Reasoning**: research/2026-12-11.md marks it superseded.
- **Reviewed in**: reviews/2026-12-11.md (outcome checked on disk)
- **Source**: research/2026-12-04.md ▸ Spec sync row 8; `dcb4dbc3f`, `67bf631a3`; `workflow-designer.md:429` "(built 2026-12-01)"
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: workflow-designer.md header Status (`:3`): "version pinning (D.8) built and dev-validated 2026-11-24 behind `AGENT_VERSION_PINNING_ENABLED` (§23, outcome in §23.6)." → append: "Sharing with people (Can use / Can edit, §11.1) built 2026-12-01; a shared workflow carries the Agents it needs (`agent_shares.py`). A fourth step kind, `script`, is proposed in `workflow-script-steps.md`."
- **Status**: resolved 2026-12-11

### [2026-11-06] Spec sync: multi-agent-patterns.md §4 table, §8 and staleness table (`resolve_turn_agent` exists) → RESOLVED — **SHIPPED**
- **Decision**: already fixed in the doc by an earlier edit.
- **Reasoning**: "Today ~450 lines inline" is gone and `multi-agent-patterns.md:107` names `resolve_turn_agent` (research/2026-12-11.md ▸ Spec sync).
- **Reviewed in**: reviews/2026-12-11.md (outcome checked on disk)
- **Source**: research/2026-11-06.md ▸ Spec sync row 4
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: a "doesn't exist yet" claim and a staleness row that's now settled
- **Notes**: `:97` "Today ~450 lines inline", `:236`, `:278`. Evidence: `apis/inference_api/chat/routes.py:4073`, `7891266fc`.
- **Status**: resolved 2026-12-11

### [2026-11-06] Drop `strands-agents-tools`: vendor a byte-identical calculator, delete the pillow override → RESOLVED — **DECLINED**
- **Decision**: decline, logged by default as announced in reviews/2026-12-04.md ("vendor the calculator inside the Strands bump PR … otherwise the next prep logs a decline by default").
- **Reasoning**: #2749 keeps `strands-agents-tools==0.8.8`; four cycles without a pick. See `decisions.md` ▸ [2026-12-11].
- **Reviewed in**: reviews/2026-12-11.md (logged by default; revert to re-open)
- **Source**: research/2026-11-06.md ▸ Top 5 #1; https://github.com/strands-agents/tools/releases/tag/v0.9.0
- **Surface**: backend
- **Effort × Impact**: L × M
- **Subtracts**: yes: a deprecated dependency (0.9.0 turns every tool into an ImportError, and pre-0.9.0 gets no updates), the pillow override at `backend/pyproject.toml:164-173`, the `strands_tools.calculator` warm-up entry, and a Dependabot bump that would break import
- **Notes**: the only imports are `tool_registry.py:93` and `warmup.py:59`. Upstream's migration maps `calculator` to `vended_tools.shell` running `python3 -c`, which isn't acceptable. Keep the tool name and input schema identical so `toolConfig` doesn't change, and check it against `tests/fixtures/bedrock_golden_requests.json`.
- **Status**: resolved 2026-12-11

### [2026-11-13] Spike the AgentCore Runtime V2 build-warmup hook in place of holding `/ping` → RESOLVED — **DECLINED**
- **Decision**: decline turning the hook on in dev, logged by default as announced in reviews/2026-12-04.md ("Ship, or decline it here. It won't be carried a third time"). The spike itself shipped (#2481) and stays built behind `CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED`.
- **Reasoning**: the switch has been `false` in `development` since 2026-11-26, across three reviews. See `decisions.md` ▸ [2026-12-11].
- **Reviewed in**: reviews/2026-12-11.md (logged by default; revert to re-open)
- **Source**: research/2026-11-13.md ▸ Top 5 #3; https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-lifecycle-hooks.html; https://aws.amazon.com/about-aws/whats-new/2026/11/new-agentcore-runtime-default/
- **Surface**: infrastructure (`inference-agentcore-construct.ts`, backend.yml `UpdateAgentRuntime`) + backend (`apis/inference_api/warmup.py`, a hook route)
- **Effort × Impact**: M × M
- **Subtracts**: yes, on V2: the "hold `/ping` until warm" ordering contract (`warmup.py:14-21`), and warm-up failures that show up on a user's first turn instead of at deploy
- **Unlocks**:
  - a `disk` phase for pre-reading files into the snapshot
- **Notes**: V2 only (a `ValidationException` on V1, and prod is V1). The hooks share a fixed 120 s limit. An update that omits `hooksConfiguration` removes the hooks. Run it as part of the V2 readout, not alone. V2 is now AWS's default for new Runtimes; our default is still `'V1'` (`config.ts:1275`).
- **Status**: resolved 2026-12-11

### [2026-11-27] Get the nightly green: clear the orphaned sandbox VPCs, sweep them in teardown, and replace the `held_bytes` wall-clock assertion → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-04] "Merge #2643: drop the nightly's ephemeral deploy track".
- **Reasoning**: #2643 removes the ephemeral deploy track instead of sweeping its VPCs; the `held_bytes` assertion it also targeted passes in the nightly's backend job as of 2026-12-04. research/2026-12-04.md asked to supersede it.
- **Reviewed in**: reviews/2026-12-04.md (outcome checked on disk; no decision needed)
- **Source**: research/2026-11-27.md ▸ Top 5 #1; nightly runs 11-21, 11-23 → 11-27; read-only `describe-vpcs` on dev; PR #2498 ("No nightly eval run has published since 2026-11-23")
- **Surface**: infrastructure + CI (`.github/workflows/nightly-deploy-pipeline.yml` teardown; the code-sandbox VPC in `code-interpreter-construct.ts`) + backend tests (`tests/apis/shared/files/test_held_bytes.py:50-68`)
- **Effort × Impact**: L–M × H
- **Subtracts**: yes: a wall-clock bound in the suite (`per_call_ms < 1.0`, failing under coverage every night), and a VPC cleanup that would otherwise recur after every failed teardown
- **Unlocks**:
  - nightly evals publishing again, for the efficiency review's quality pillar and the 1.41.0 release readout
- **Notes**: the deploy fails `CREATE_FAILED AWS::EC2::VPC … maximum number of VPCs has been reached` from 11-24. The dev account holds six VPCs, two of them `nightly-develop-code-sandbox-vpc`, tagged with two `nightly-develop-PlatformStack` stack ids that no longer exist, and neither has an ENI left. Hypothesis: since PR 2245 a stack makes two VPCs, and the teardown deletes the stack but leaves the sandbox VPC. Deleting the two orphans is an ops step that needs a human's go-ahead.
- **Status**: resolved 2026-12-04

### [2026-11-27] Strands bump to 1.67.0 → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-12-04] "Strands bump to 1.69.0".
- **Reasoning**: The bump never opened; scoping/strands-1-69-0-readout.md says skip 1.67.0, and its checklist carries the 1.67.0 readout's items forward.
- **Reviewed in**: reviews/2026-12-04.md (outcome checked on disk; no decision needed)
- **Source**: research/2026-11-27.md ▸ Top 5 #2; scoping/strands-1-67-0-readout.md
- **Surface**: backend (`backend/pyproject.toml`, `uv.lock`)
- **Effort × Impact**: L × M
- **Subtracts**: yes: blank completed turns on a `tool_use` stop with no `toolUse` block (#6218 now retries, then raises). `sort_tools=True` in place of our own tool ordering is a later, deliberate follow-up
- **Unlocks**:
  - dynamic tool loading (#5699) and `MCPClient(auto_reconnect=True)` (#5297) become reachable options
- **Notes**: no blocking gate. The PR owes the golden-request test (not run here: the main checkout's venv is stale), `test_tool_config_order.py`, the full suite, a #6218 test (`stream_error`, metered retry), the `ModelProxy` benchmark, one catalog read for a Mantle GPT-5.6/6 row (#6291), and the dev smoke resume rows.
- **Status**: resolved 2026-12-04

### [2026-11-03] A compaction's own re-write is counted as `wastedUsd` → RESOLVED — **SHIPPED**
- **Decision**: shipped as #2545 (`eca26c103`, 2026-11-28): `compactionRewrite` / `documentRewrite` on the `C#` row, split out of unexplained waste in the release ledger.
- **Reasoning**: reviews/2026-11-27.md ▸ #3 said ship or decline; it shipped the next day.
- **Reviewed in**: reviews/2026-12-04.md (outcome checked on disk; no decision needed)
- **Source**: the same dev probe (#1850 follow-up)
- **Surface**: backend (`apis/shared/observability/prompt_cache.py` `classify_cache_status` / `compute_wasted_usd`, the `C#` row writer, `GET /admin/costs/sessions/{id}/calls`, the PromptCache EMF)
- **Effort × Impact**: L × M
- **Subtracts**: yes — removes a false waste signal from every compacting session's cost readout
- **Unlocks**: a `wastedUsd` that means "avoidable", so the compaction-spiral and partial-miss signals stand out instead of being diluted by every ordinary cut
- **Notes**: a cut costs one re-write of what survives, by design (`compaction_policy.py`: "Under Bedrock caching a cut costs one re-write of what *survives*"). But the first call after it reads only the tools+system segment and writes the rest, so `classify_cache_status` labels it `partial_miss` and prices it into `wastedUsd`. On the dev probe both post-cut calls landed there: $0.58 and $0.20, **30%** of the session's $2.62. There is no exemption, unlike `agentSwitched` / `modelSwitched`. Mark the call that first runs on a new compaction checkpoint (the `compaction` event's `newCheckpoint` is already known at the head of that turn) as `compactionRewrite` and subtract it the same way, keeping it out of `AvoidableMiss`. Keep the death-spiral case visible: a **forced** cut (`forced: true`, disarmed at the hard ceiling) that repeats is still waste, so exempt only the first call after each checkpoint, never a run of them.
- **Status**: resolved 2026-12-04

### [2026-10-02] Headless runs never pause for a human: withhold interactive tools or classify the pause → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by answer-from-inbox (`43aa0108c`, `b9d109d50`): a headless run that pauses is recorded `needs_user`, leaves an inbox row and is answered from the bell.
- **Reasoning**: The "classify the pause" half shipped in another form. Recommended superseded in reviews/2026-11-27.md ▸ Carried Over; logged by default here, as that review announced. Revert this move to re-open.
- **Reviewed in**: reviews/2026-12-04.md (logged by default (announced in reviews/2026-11-27.md))
- **Source**: research/2026-10-02.md
- **Surface**: backend
- **Effort × Impact**: L × M
- **Subtracts**: yes. `ask_user_question` and `request_user_login` leave the headless `toolConfig`.
- **Status**: resolved 2026-12-04
- **Status 2026-10-09**: not started. New context: #1527 confirms in prod that `_resolve_enabled_tools_snapshot` snapshots every tool a role allows, which is why schedules hit duplicate-name clashes. reviews/2026-10-09.md ▸ #6 recommends shipping this as the follow-on to #1.
- **Status 2026-10-16 (review)**: not started; still the natural follow-on to #1527. reviews/2026-10-16.md ▸ #8.
- **Status 2026-11-03 (review)**: not started (fourth cycle). `needs_input` exists only in `apis/shared/handoff/turn.py`. reviews/2026-11-03.md ▸ #6.

### [2026-10-23] Spike: register OAuth-gated MCP tools from the admin allowlist and ask consent on first use, not at pre-flight → RESOLVED — **DECLINED**
- **Decision**: decline; see decisions.md ▸ [2026-12-04].
- **Reasoning**: Carried unmarked since reviews/2026-11-20.md; logged by default here, as reviews/2026-11-27.md announced.
- **Reviewed in**: reviews/2026-12-04.md (logged by default (announced in reviews/2026-11-27.md))
- **Source**: research/2026-10-23.md ▸ Top 5 #4 (LibreChat #17225)
- **Surface**: backend (`external_mcp_client.py`, tool build pre-flight, `OAuthConsentHook`)
- **Effort × Impact**: M × M
- **Subtracts**: yes — the failing pre-flight and per-turn `oauth_required` re-emit for allowlisted servers; `toolConfig` no longer changes when consent lands
- **Unlocks**: first turns that don't wait on an unconnected OAuth server (5.8 s p50 today)
- **Notes**: allowlist schemas can go stale; check freshness after consent, on first use. Measure TTFT and one consent → resume on dev before deciding.
- **Status**: resolved 2026-12-04

### [2026-10-09] Ignore IME-composition Enter in every Enter handler, and restore focus after a question/approval prompt settles → RESOLVED — **DECLINED**
- **Decision**: decline; see decisions.md ▸ [2026-12-04].
- **Reasoning**: Carried unmarked since reviews/2026-11-20.md; logged by default here, as reviews/2026-11-27.md announced.
- **Reviewed in**: reviews/2026-12-04.md (logged by default (announced in reviews/2026-11-27.md))
- **Source**: research/2026-10-09.md ▸ Top 5 #4 (assistant-ui #9155, #9141)
- **Surface**: frontend (`chat-input.component.ts:2084,2163`, `session-list.ts:496`, `topnav.ts:188`, `user-question-prompt.component.ts:164,622-650`, `project-overview.component.ts:137`)
- **Effort × Impact**: L × M
- **Subtracts**: consolidates — one `isImeEnter()` helper replaces one partial guard and five missing ones
- **Unlocks**: correct sends for Japanese, Chinese and Korean typists on desktop
- **Status**: resolved 2026-12-04

### [2026-10-23] Require the test checks, on an up-to-date branch (or a merge queue), before merging into `develop` → RESOLVED — **DECLINED**
- **Decision**: decline; see decisions.md ▸ [2026-12-04].
- **Reasoning**: Carried unmarked since reviews/2026-11-20.md; logged by default here, as reviews/2026-11-27.md announced.
- **Reviewed in**: reviews/2026-12-04.md (logged by default (announced in reviews/2026-11-27.md))
- **Source**: research/2026-10-23.md ▸ Top 5 #2
- **Surface**: CI / repo settings (`protect-develop` ruleset 14253197)
- **Effort × Impact**: L × M
- **Subtracts**: yes — fix-forward commits (`76ce5402`, `68118d61`) and red `develop` Backend Deploys from skewed or stale merges (4 of 5 failures this window; #1455 merged on a PR CI run from 10-06)
- **Notes**: the ruleset has no `required_status_checks`. Path-filtered jobs that skip will block a required check — likely needs an always-run aggregator job. Strict vs. merge queue is Phil's call at ~90 PRs/week.
- **Status**: resolved 2026-12-04

### [2026-10-16] Re-price AgentCore Memory under consumption billing and add it to the per-session cost model → RESOLVED — **DECLINED**
- **Decision**: decline; see decisions.md ▸ [2026-12-04].
- **Reasoning**: Carried unmarked since reviews/2026-11-20.md; logged by default here, as reviews/2026-11-27.md announced.
- **Reviewed in**: reviews/2026-12-04.md (logged by default (announced in reviews/2026-11-27.md))
- **Source**: research/2026-10-16.md ▸ Top 5 #5; https://aws.amazon.com/about-aws/whats-new/2026/10/agentcore-memory-consumption-based-pricing
- **Surface**: backend + docs (`TurnBasedSessionManager` event sizes and restore volume, admin cost surfaces, platform cost sync)
- **Effort × Impact**: L × M
- **Subtracts**: no — addition only, justified because the 365-day retention decision and restore/prefetch on the turn path were priced against a model AWS replaced on 10-06 (now $1.00/GB ingest, $0.20/GB retrieve, $0.10/GB-month; 12 KB minimum and 64 KB maximum billable per event)
- **Unlocks**: an all-in cost per conversation (model plus Memory)
- **Notes**: deliver it as a readout first: one week's `CreateEvent`/`ListEvents` volumes, the old versus new monthly cost, and the split across ingest, retrieval and storage. Build nothing until the number says to.
- **Status**: resolved 2026-12-04

### [2026-11-20] Move the hosted FastMCP servers to 4.2.x, and drop the tolerant multi-select branch we'd otherwise write → RESOLVED — **SUPERSEDED**
- **Decision**: replaced by [2026-11-27] "Re-target the hosted FastMCP servers at exactly 4.2.6, with listen streams off".
- **Reasoning**: 4.2.5 turned listen streams on by default and 4.2.4 carries an OAuth-proxy security fix, so the target moved from "4.2.x" to exactly 4.2.6 with `FASTMCP_ENABLE_SUBSCRIPTIONS_LISTEN=false`. The research doc (2026-11-27 ▸ FastMCP) asked to close this one.
- **Reviewed in**: reviews/2026-11-27.md (outcome checked on disk; no decision needed)
- **Source**: research/2026-11-20.md ▸ Top 5 #3; https://github.com/PrefectHQ/fastmcp/releases/tag/v4.2.0 (#6361), /v4.2.1 (security), /v4.2.3
- **Surface**: external MCP server repos; in this repo, a note in `docs/specs/mcp-elicitation.md` beside `apis/shared/mcp_elicitation/forms.py`
- **Effort × Impact**: L × M
- **Subtracts**: yes: a normaliser branch never written; closes the [2026-11-13] FastMCP ≤4.1.x risk
- **Unlocks**:
  - servers publishing skills next to their tools (`skills/list`, digest-checked `read_skill`)
- **Notes**: 4.2 needs Python ≥ 3.11. Diff an OpenAPI-built server's error responses (4.2.3 turns a missing path argument from a 500 into a validation error).
- **Status**: resolved 2026-11-27

### [2026-11-20] Spec sync: workflow-runs.md §0 Status (W.2–W.4a built too) → RESOLVED — **SHIPPED**
- **Decision**: fixed on disk: `docs/specs/workflow-runs.md:3` now names step 1 and step 2 as built and dev-validated.
- **Reasoning**: research/2026-11-27.md ▸ Spec sync asked to close it.
- **Reviewed in**: reviews/2026-11-27.md (outcome checked on disk; no decision needed)
- **Source**: research/2026-11-20.md ▸ Spec sync row 7
- **Surface**: docs
- **Effort × Impact**: L × L
- **Notes**: "PR-W.1 (the run row, its routes and the flag) built 2026-11-20." → "PR-W.1 to W.4a built 2026-11-20 (#2189, #2195, #2193, #2194); W.4b and W.4c open."
- **Status**: resolved 2026-11-27

### [2026-09-16] Compaction v2 (#835) go/no-go — re-evaluate once the model-relative stack has a week of data → RESOLVED — **DECLINED**
- **Decision**: decisions.md ▸ [2026-10-09] Declined as scoped — compaction v2's frozen-segment engine.
- **Reasoning**: drafted 2026-10-09; reviews/2026-11-13.md said the next prep would log it unless Phil objected, and no objection came.
- **Reviewed in**: reviews/2026-11-20.md (logged by default after six unmarked weeks; see decisions.md)
- **Source**: `docs/specs/compaction-v2-versioned-prefix.md` §7 (gate criteria) vs the stack just built, which implements v2's I3 (hysteresis/floor) and I4 (paid-when-free) as policy on the v1 machinery.
- **Surface**: backend — `TurnBasedSessionManager` vs Strands `SummarizingConversationManager` + `compression/` helpers (the engine swap v2 proposes); upstream `main` is also growing a first-party context-manager/offloading stack (#4254 et al., noted 2026-09-11) that would collide with a hand-built engine.
- **Effort × Impact**: L × M (if go) — the policy layer maps onto v2 unchanged, so the remaining value of v2 is the frozen-segment engine (I1/I2/I6), i.e. removing custody of slice/summary/restore-derivation code.
- **Subtracts**: yes, if go — `_apply_compaction`'s slicing, `_retrieve_session_summaries`, `_prepend_summary_to_first_message`.
- **Status**: open — **defer until the stack's metrics exist.** v2's own go criteria (over-threshold sessions > ~3% of active or > ~15% of spend; or `partial_miss` waste from compaction-state mutation > ~$50/month post-fixes) are now measurable from `CompactionForced`, `CompactionApplied` and the ledger. Decide with numbers, and weigh against adopting upstream's context manager when it ships rather than v2's hand-built engine.

### [2026-09-04] Enforce platform-before-backend on a develop push → RESOLVED — **DECLINED**
- **Decision**: decisions.md ▸ [2026-10-09] Declined — enforce platform-before-backend on a `develop` push.
- **Reasoning**: drafted 2026-10-09; reviews/2026-11-13.md said the next prep would log it unless Phil objected, and no objection came.
- **Reviewed in**: reviews/2026-11-20.md (logged by default after six unmarked weeks; see decisions.md)
- **Source**: reviews/2026-09-04.md ▸ Proposal #4 — direct observation by `kaizen-review-prep`; **not** in research/2026-09-04.md, which reported zero CI failures in the window. Run [33559336336](https://github.com/Boise-State-Development/agentcore-public-stack/actions/runs/33559336336).
- **Surface**: CI — `.github/workflows/backend.yml` (the `Deploy inference-api image to AgentCore Runtime` job) and/or a shared concurrency group with `platform.yml`. No application code.
- **Effort × Impact**: L–M × M–H
- **Subtracts**: yes — an unenforced deploy-order convention that lives only in `CLAUDE.md` prose, plus one class of red develop build that presents as a flake and self-heals on the next push.
- **Status**: open — **the only CI failure in the 7-day window, and it was a real one.** `[inference-api] Failed to get-agent-runtime — runtime may not exist yet.` → `exit 3` at 2026-09-01T21:17Z. **Platform Stack** and **Backend Deploy** were both triggered by the same develop push at `21:07:5x` (the #904 merge); Platform Stack succeeded, the runtime step did not — consistent with `get-agent-runtime` being called while CFN was mid-replace on the Runtime resource. Fix: serialize the two workflows, or gate the inference-api job on platform completion, and make the read retry instead of exiting 3. ⚠️ Check against the known GSI deploy-ordering trap first — a shared concurrency group has previously **cancelled** a run rather than queueing it, which is a worse failure than the one being fixed.

### [2026-09-04] Derive `missCause` from the fingerprint that flipped → RESOLVED — **DECLINED**
- **Decision**: decisions.md ▸ [2026-10-09] Declined — derive `missCause` from the fingerprint that flipped.
- **Reasoning**: drafted 2026-10-09; reviews/2026-11-13.md said the next prep would log it unless Phil objected, and no objection came.
- **Reviewed in**: reviews/2026-11-20.md (logged by default after six unmarked weeks; see decisions.md)
- **Source**: research/2026-09-04.md ▸ Top 5 #3 — https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md (2.1.260, 2.1.251) + https://github.com/GautamTalksDev/mcp-pin/blob/main/docs/findings/2026-09-03-schema-drift.md
- **Surface**: backend — `apis/shared/observability/prompt_cache.py` (where `cacheStatus` is derived), `agents/main_agent/session/hooks/prefix_fingerprint.py` (where the three hashes are computed), `GET /admin/costs/sessions/{id}/calls`, the admin cost-anatomy page, and the debugging quick-reference in `CLAUDE.md`
- **Effort × Impact**: L–M × H
- **Subtracts**: yes — the manual hash-diff ritual `CLAUDE.md` currently instructs a human to perform on every cost-spike investigation ("the hash that changed between consecutive calls names the cache-buster"). Everything needed is already stored; nobody has written the comparison.
- **Unlocks**: naming a cause we currently **cannot see at all**. An external MCP server that edits a tool's `inputSchema` between turns re-writes our cacheable prefix with no deploy of ours and no description change for a human to spot — measured in the wild at **17 schema/annotation-only changes across 248 servers in 27 hours**. Verified locally that `toolConfigHash` hashes `get_all_tool_specs()` (full specs *including* `inputSchema`), so we already **detect** this class; a `tools_changed` label on a row with no deploy is the first time we could **attribute** it.
- **Status**: open — cheapest high-leverage item after #1. Labels available essentially for free: `tools_changed`, `system_prompt_changed`, `history_changed`, `agent_switched` (the `agentSwitched` flag already exists), `ttl_expired`, `cold_start`. Claude Code shipped exactly this in 2.1.260 ("a likely cause for prompt-cache misses"), which is corroboration the ergonomics are worth it.

### [2026-11-14] Spike concurrent tool execution, serializing only the tools that can't run in parallel → RESOLVED — **SHIPPED**
- **Decision**: Built behind the in-development `CONCURRENT_TOOL_EXECUTION_ENABLED` in `763db2779`; on in the `development` GitHub environment since 2026-11-14.
- **Reasoning**: The spike became the build. The dev fan-out timing it lists as left belongs to the flag's promotion, not to this entry.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: scoping/strands-1-55-to-1-63-adoption-audit.md ▸ #1; public middleware (harness-sdk#4976, 1.62)
- **Surface**: backend (`agents/main_agent/core/agent_factory.py:372-385`, a new `ExecuteToolStage` middleware beside `integrations/mcp_elicitation.py`)
- **Effort × Impact**: M × M–H
- **Subtracts**: yes: a stale constraint. `SequentialToolExecutor` was chosen "to prevent concurrent browser operations … Playwright errors with NovaAct". NovaAct and Playwright are gone, the browser is raw CDP, and `browser/session_pool.py:107` already locks per session
- **Unlocks**:
  - a tool batch of N independent calls takes ≈ max d instead of Σd (a three-read fan-out saves ≈ 3 s; prod session `aecd387d` ran 18 calls in series)
- **Notes**: TTFT 0 (after the first token), 0 tokens, `toolConfig` unchanged. Results land in completion order but are appended once and persisted, so history stays byte-stable. Serialize anything that writes a shared resource (browser, Code Interpreter, the Office writers, artifacts, `my_skill_*`) behind one per-session lock, and allowlist the parallel-safe reads. Settle first: harness-sdk#4713 (open: `ConcurrentToolExecutor` swallows a `BaseException`, so check `_CooperativeStopSignal` and `CancelledError`), two interrupts raised in one batch, and `agent_status` / `ui_resource` frame order. Behind a rollout switch. Measure turn duration on a dev fan-out, and the multi-tool-batch share of prod turns from the ledger's `#TOOL#` rows
- **Status**: built 2026-11-14 behind the in-development `CONCURRENT_TOOL_EXECUTION_ENABLED` (off everywhere), in the PR that adds `core/tool_concurrency.py`. The policy fails closed: only `PARALLEL_SAFE_TOOLS`, `___WebSearch`, and MCP tools with `readOnlyHint` (not `destructiveHint`) overlap. Settled in tests against a real Strands agent: #4713 is guarded (a stray `BaseException` becomes an error result, and a real cancel still re-raises); interrupts pause and resume without re-running the batch's other calls; results keep toolUse order (after a resume, the pre-pause results come first). Abandoning the stream lets the batch finish under either executor, which is today's behaviour. `CDK_CONCURRENT_TOOL_EXECUTION_ENABLED=true` set on the `development` GitHub environment 2026-11-14. Left: a three-read fan-out on dev and the turn-duration delta

### [2026-11-14] Pass a per-turn `cancel_signal` and stop clearing Strands' private `_cancel_signal` → RESOLVED — **SHIPPED**
- **Decision**: `b49d7af91` (PR 2091).
- **Reasoning**: Built, and found Stop had never reached Strands in production. The smoke `stop_mid_answer` row covers what's left.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: scoping/strands-1-55-to-1-63-adoption-audit.md ▸ #2; `agent.cancel` docstring (harness-sdk#4833, 1.62): "for cancellation driven from outside the agent … pass a `cancel_signal` into the invocation instead"
- **Surface**: backend (`apis/inference_api/chat/routes.py:221-248`, `agents/main_agent/streaming/stream_coordinator.py:221-248` and `:709`)
- **Effort × Impact**: L × M
- **Subtracts**: yes: the `_cancel_signal` half of `reset_cancellation_state`, a write to a private SDK attribute, and with it the sticky-Stop class (#741/#751) for that signal
- **Notes**: create a `threading.Event` per turn, pass `cancel_signal=` to `stream_async`, and have `_mark_session_cancelled` set it instead of calling `agent.cancel()`. Strands mirrors it onto the internal signal, in-flight MCP calls included. An event scoped to one invocation cannot leak onto the cached agent. Keep `session_manager.cancelled` and its reset (`StopHook` and the coordinator read it). Cost 0; one watcher task per turn
- **Status**: built 2026-11-14, PR 2091. It turned out to be a bug fix too: `_mark_session_cancelled` got the `ChatAgent` wrapper, which has no `cancel()`, so Stop had never reached Strands in production. Left: the dev smoke `stop_mid_answer` row and a Stop during a slow MCP call

### [2026-11-14] Docs sync after the Strands 1.55 → 1.63 adoption audit → RESOLVED — **SHIPPED**
- **Decision**: `bd5dd7bb7` (2026-11-14).
- **Reasoning**: The entry's own status says to close it at review.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: scoping/strands-1-55-to-1-63-adoption-audit.md ▸ #3, #4, #5, #7
- **Surface**: docs (`docs/kaizen/standing-watches.md` §2a rows 1 and 3; `docs/kaizen/decisions.md` 2026-05-18; this file's [2026-07-17] `Limits` entry)
- **Effort × Impact**: L × M
- **Subtracts**: yes: two stale instructions, one of which would ship a cost regression if followed
- **Notes**: (a) Row 1 (`usage_normalization` cache-write shim) retired in #1683; strike it. (b) Row 3 says to adopt `apply_cache_config` and retire `build_prompt_cache_key`. Ours is prefix-derived and shared across conversations (`bedrock_responses.py:274-294`); upstream's is `strands-<session_id>` (#4083), so a swap makes every new GPT conversation's first call write the static prefix instead of reading it. Since 1.64 a `cache_config` also turns on the +11.8% checkpoint. Rewrite the row as "keep ours", with `probe_gpt56_cache_rates.py` as the gate. The 1.63 → 1.65 readout (PR #2080, its row 7) reaches the same verdict independently. Cite it for the 1.64 half. (c) Add to decisions.md 2026-05-18's re-open condition: since 1.63 (#5446) a Strands `context_manager` raises on any `RepositorySessionManager`, and `AgentCoreMemorySessionManager` is one. (d) Note on [2026-07-17] that #5288 makes limits and usage request-wide across nested agents (`InvocationContext`), and that the interactive lane has no `limits=` today
- **Status**: done 2026-11-14 for (a), (b) and (c), plus a correction note on research/ and reviews/2026-09-25 that `requestTimeout` (#4408) is TypeScript-only. (d) was already written onto the [2026-07-17] entry in the audit PR. Close at review.

### [2026-11-13] Escalation: delete the orphaned ALB access-log bucket and make the nightly self-heal (10 red nights) → RESOLVED — **SHIPPED**
- **Decision**: `8ace78f5f` (2026-11-14).
- **Reasoning**: Nightly Build & Test has been green every night from 2026-11-15 through 2026-11-20.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-13.md ▸ Top 5 #1; nightly runs 41804576559 → 43398420487
- **Surface**: CI (`scripts/nightly/teardown.sh`, `scripts/nightly/clear-failed-stack.sh`)
- **Effort × Impact**: L × H
- **Subtracts**: yes: red nightlies every night 11-04 → 11-13 (135 PRs merged without the nightly pass) and every future manual unstick
- **Notes**: **Supersedes [2026-11-06] "Nightly: delete the orphaned ALB access-log bucket…"**, which was never reviewed because no review-prep ran for the 11-06 research. Every deploy fails at change-set validation: "`nightly-develop-alb-access-logs` already exists". Delete the bucket by hand once. Then have `clear-failed-stack.sh` delete a fixed-name bucket that exists without a stack, and have `teardown.sh` re-empty the bucket before deleting it.
- **Status**: resolved (shipped)

### [2026-11-13] Pre-bump gate for Strands 1.65: refuse a null interrupt response at the route; pin tool-spec order → RESOLVED — **SHIPPED**
- **Decision**: `8a8ba4f02` (#2082), then the bump in `2d03e7ccd`.
- **Reasoning**: Null responses are refused before the lease; the order test turned #5700 into a known quantity (now tracked as #5933 `sort_tools`).
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-13.md ▸ Top 5 #5; https://github.com/strands-agents/harness-sdk/pull/4471; https://github.com/strands-agents/harness-sdk/issues/5700
- **Surface**: backend (`apis/inference_api/chat/models.py:42`, resume route, tests) + CLAUDE.md interrupt rows
- **Effort × Impact**: L × M
- **Subtracts**: yes: a silent forever-pause today, and stale "re-raise forever" wording in three CLAUDE.md rows after the bump
- **Notes**: with #4471, `resume()` raises `ValueError` on `None`. #5654 validates restored interrupts (run the smoke interrupt/resume rows on the bump). #5700 may sort tool specs by name by default, so a test that records whether our order already matches turns that into a known no-op or a known one-time re-write.
- **Status**: resolved (shipped)

### [2026-11-13] Spec sync: agent-handoffs-and-consults.md §2 phase table (0a built, 0b built) → RESOLVED — **SHIPPED**
- **Decision**: `919ce5009` (PR-0.5 backend).
- **Reasoning**: Rows 0a and 0b now read "Built and dev-validated" on `develop`.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-13.md ▸ Spec sync S2
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: stale phase status
- **Notes**: `:101` "In progress: PR-0.1–0.3 built" → "Built: PR-0.1–0.3c"; `:104` "Proposed" → "Built: PR-0.3b–0.4a; dev check of files by reference pending (#2033)".
- **Status**: resolved (shipped)

### [2026-11-06] Spec sync: multi-agent-patterns.md §3, §4.2 and staleness table (pin is 1.63.0) → RESOLVED — **SUPERSEDED**
- **Decision**: The pin rows now say 1.65.0 (`bd5dd7bb7` and the 1.65 bump).
- **Reasoning**: The doc was synced past the version this entry asked for.
- **Reviewed in**: reviews/2026-11-20.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-06.md ▸ Spec sync row 1
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: stale version claims
- **Notes**: `:57`, `:126`, `:274` say 1.57.2; `backend/pyproject.toml:73` is 1.63.0 (`aff220f63`). Supersedes [2026-11-03] *Spec sync: … (pin is 1.61.1, not 1.57.2)*.
- **Status**: resolved (superseded)

### [2026-11-06] Nightly: delete the orphaned ALB access-log bucket that last week's teardown fix leaves behind → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] *Escalation: delete the orphaned ALB access-log bucket and make the nightly self-heal*.
- **Reasoning**: Same fix; the newer entry carries ten nights of evidence. No review ran for 11-06.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-06.md ▸ Top 5 #2; nightly runs 41804576559, 41999548718, 42192443357; `b717c10da`
- **Surface**: CI (`scripts/nightly/teardown.sh`, `scripts/nightly/clear-failed-stack.sh`)
- **Effort × Impact**: L × M
- **Subtracts**: yes: red nights 11-04 → 11-06 and the next manual unstick
- **Notes**: 11-04 teardown ended with `DELETE_FAILED … [AlbAlbAccessLogBucketA14538BD]`; 11-05 and 11-06 deploys failed on "`nightly-develop-alb-access-logs` already exists" (fixed name, `alb-construct.ts:166`). Hypothesis, asserted: the ALB keeps delivering logs after the bucket is emptied, so the retained bucket's Cloud Control delete also fails. Fix: re-empty right before `delete_retained_resource` and retry once; have `clear-failed-stack.sh` delete a stackless bucket with the fixed name. Also seen in the window: three different time-dependent test failures (`test_spent_rate_degrades_to_lexical`, device-grant `test_concurrent_authorizes_all_succeed` for the third time, `test_ttfb_under_200ms_with_x_accel_buffering`).
- **Status**: open

### [2026-11-06] Spike AgentCore Web Answer against our WebSearch connector → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] *One web-search spike, three arms*.
- **Reasoning**: Web Answer is one arm of the three-arm spike.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-06.md ▸ Top 5 #3; https://aws.amazon.com/about-aws/whats-new/2026/11/web-answer-amazon-bedrock/
- **Surface**: backend + catalog (Gateway connector config, metering, `WebSearchDefaultsHook`)
- **Effort × Impact**: M × M
- **Subtracts**: possibly: multi-round search-read-synthesize loops on research questions. Addition only until measured.
- **Unlocks**:
  - a bounded, cited web answer in one Gateway tool call
- **Notes**: GA 11-05, us-east-1 only, per-call price unpublished. Measure about 10 prompts on tokens, model rounds, final-answer latency and citations. Find out how it bills (it needs a catalog row or `UnmeteredModelCall` fires).
- **Status**: open

### [2026-11-06] Spec sync: agent-handoffs-and-consults.md header (Phase 0 built through PR-0.3c) → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] *Spec sync: agent-handoffs-and-consults.md header (Phase 0 built through PR-0.4a)*.
- **Reasoning**: Newer text, same line.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-06.md ▸ Spec sync row 5
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: "Draft proposal. Not scheduled."
- **Notes**: PR-0.3a `7c5e3fd59`/`585960efc`, PR-0.3b `759cba8b6`, PR-0.3c `0356ea594` merged. Supersedes [2026-10-23] *Spec sync: agent-handoffs-and-consults.md header (Status line)*.
- **Status**: open

### [2026-11-06] Spec sync: multi-agent-patterns.md §8 sequence step 1 (Phase 0 merged) → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] *Spec sync: multi-agent-patterns.md §8 step 1 and staleness table*.
- **Reasoning**: Newer text, same line.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-06.md ▸ Spec sync row 6
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes: a stale "as specced"
- **Notes**: `:235`. Supersedes [2026-10-23] *Spec sync: multi-agent-patterns.md §8 (sequence step 1)*.
- **Status**: open

### [2026-11-03] Take Strands 1.63.0 with a written readout, then curate Haiku 5.5 → RESOLVED — **SHIPPED**
- **Decision**: bump shipped as #1850 (`aff220f63`, dev-validated on Runtime version 796); Haiku 5.5 curated in #1853 (merged 2026-11-04); the Opus/Haiku 5.5 thinking binding followed in #1890 (`641f8168a`).
- **Reasoning**: Both halves are on `develop`. The open follow-ups live in their own entries ([2026-11-03] Opus 5.5 drop-block attribution half, `document_extract` mechanism).
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-03.md
- **Surface**: backend
- **Effort × Impact**: M × H
- **Subtracts**: yes — the preserved-thinking probe item and the stale caching comment in `model_config.py`
- **Unlocks**: Haiku 5.5 as the cheap default
- **Status**: open
- **Status 2026-11-03**: bump in review as #1850 (`feature/strands-1.63.0`). Readout: (a) #5645 would send `maxTokens` from Strands' `model_info.json`, which gives Sonnet 4.6 128K against a 64K card, so `to_bedrock_config` and the extractor opt out with `max_tokens=None`; (b) the cache predicate is unchanged for every id we run; (c) #4618 not shipped, `metrics.py` byte-identical. `model_info` re-resolves on every read (upstream `format_request` 22 → 102 µs), memoized in `CountTokensBedrockModel` (ours: 22 µs on both). Open: the Haiku 5.5 row, and our Opus 4.7 row's 64K output cap (card says 128K).
- **Status 2026-11-03 (later)**: bump **shipped** in #1850 (merge `570fee9f`) and dev-validated on Runtime version 796.
  - **Smoke matrix:** 12 PASS / 0 FAIL / 5 SKIP before and after, with every row the same status.
  - **Cache:** `second_turn_cache` read 5,571 / wrote 3,097 tokens on both runs, so the prefix is identical on the real wire.
  - **Timing:** server `turn_prelude` median 1,131 → 1,094 ms, and `agent_build.strands_agent` 6 → 6 ms.
  - **Logs:** no Runtime errors after the update.
  - **Still open:** the bump half of this entry is done. The Haiku 5.5 row is not, and see the [2026-11-03] Opus 5.5 drop-block entry above.

### [2026-11-03] Find out why Nightly Build & Test has failed on `main` for seven nights → RESOLVED — **SHIPPED**
- **Decision**: diagnosed and fixed in `b717c10da` (2026-11-03): teardown retries a failed delete, then retains and deletes what's stuck.
- **Reasoning**: The fix left one retained resource behind (the ALB access-log bucket), which is a new failure, tracked as [2026-11-13] *Escalation: delete the orphaned ALB access-log bucket*.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-03.md
- **Surface**: cross-cutting
- **Effort × Impact**: L × M
- **Subtracts**: yes — a permanently red check
- **Status**: open

### [2026-11-03] Sync the multi-agent patterns doc to the 1.61.1 pin and decide #1748 → RESOLVED — **SUPERSEDED**
- **Decision**: the pin half by [2026-11-06] *Spec sync: multi-agent-patterns.md §3, §4.2 and staleness table (pin is 1.63.0)*; #1748 merged 2026-11-03.
- **Reasoning**: Nothing left to decide; the newer pin row carries the docs edit.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-03.md
- **Surface**: cross-cutting
- **Effort × Impact**: L × M
- **Subtracts**: yes — stale pin claims
- **Status**: open

### [2026-11-03] Plan the MCP SDK path past Strands' `mcp<2.2` cap → RESOLVED — **SHIPPED**
- **Decision**: #1666 was rebased and merged 2026-11-10 at mcp 2.3.0 (`e21e194cf`), one upgrade rather than two.
- **Reasoning**: Better than the 11-03 recommendation (close #1666): the cap moved, and the PR went straight to 2.3.0.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-03.md
- **Surface**: backend
- **Effort × Impact**: L × L
- **Subtracts**: yes — avoids two successive MCP upgrades
- **Status**: open

### [2026-11-03] Spec sync: multi-agent-patterns.md §3, §4.2 and staleness table (pin is 1.61.1, not 1.57.2) → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-06] pin-is-1.63.0 row.
- **Reasoning**: Newer text, same lines.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-11-03.md
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes — stale version claims
- **Status**: open

### [2026-10-23] Take Strands 1.62.0, then curate Claude Haiku 5.5 at a 100K effective window — the probe becomes a check of #5171 → RESOLVED — **SHIPPED**
- **Decision**: shipped through its successor, [2026-11-03] *Take Strands 1.63.0* (#1850, #1853).
- **Reasoning**: The 11-03 review folded both entries into one PR; it merged.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-23.md ▸ Top 5 #1
- **Surface**: backend + catalog (`pyproject.toml`, `uv.lock`, Lambda requirements; `curated-models.ts`; `probe_bedrock_cache_point_support.py`)
- **Effort × Impact**: M × H
- **Subtracts**: yes — retires the preserved-thinking probe as a standing item (supersedes [2026-10-16] Haiku 5.5 and [2026-10-09] probe entries); no hand-built thinking-binding handling; starts Haiku 4.5's retirement path (never a hard delete)
- **Unlocks**:
  - a default ~7.7× cheaper than Haiku 4.5 on the same text below 100K (card + Price List now agree: $0.11 / $0.55 Regional; tokenizer ~30% heavier)
  - safe compaction on every preserved-thinking model (Opus 5.5 is curated today): Strands #5171 retries the Bedrock "block is bound to a different conversation" 400 with `drop_block`
- **Notes**: bump strands alone (hold strands-agents-tools 0.8.10, possible `bedrock-agentcore<1.24` conflict). Verify on dev: compact an Opus 5.5 thinking conversation, send one more turn, record 400/recovery, `cacheStatus`, and add a metric when `drop_block` engages. Row: `maxInputTokens: 100_000`, no sampling params, bracket the 512-token cache minimum, note CountTokens is unsupported on bedrock-runtime. Not the default in the same PR.
- **Status**: open
- **Status 2026-11-03 (review)**: not started. Widened by [2026-11-03] *Take Strands 1.63.0 with a written readout* (in #1833): the bump is now 1.61.1 → 1.63.0 and adds the #5645 `maxTokens` default and the `model_info` caching predicate to the readout. One PR for both entries. reviews/2026-11-03.md ▸ #3.

### [2026-10-23] Correct `CLAUDE.md`'s Price List note (GPT-6 Astra is listed) and record Astra's rates beside the 10-03 decision → RESOLVED — **SUPERSEDED**
- **Decision**: `b33649a9b` (#2037, 2026-11-13) dropped the Price List research narrative from `CLAUDE.MD`, including the "genuinely absent from both offer files" sentence.
- **Reasoning**: The false sentence is gone; recording Astra's rates beside the 10-03 decision is not worth an entry of its own.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-23.md ▸ Top 5 #5
- **Surface**: docs (`CLAUDE.md:49`, `decisions.md` ▸ [2026-10-03] Astra)
- **Effort × Impact**: L × L
- **Subtracts**: yes — a false "cards are the only source" rule for the OpenAI family
- **Notes**: 16 Astra SKUs in `AmazonBedrockFoundationModels` (us-west-2): $11 / $55 Regional, 30m write $13.75, read $1.10, long-context $22 / $82.50. Re-check GPT-5.6 and `openai.gpt-5.4` in the same query.
- **Status**: open

### [2026-10-23] Spec sync: agent-handoffs-and-consults.md header (Status line) → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] header row (via [2026-11-06]).
- **Reasoning**: Newer text, same line.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-23.md ▸ Spec sync
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes — a stale "Draft proposal. Not scheduled." (`:3`)
- **Notes**: → "Phase 0 in progress (PR-0.1 and PR-0.2 merged 2026-10-22, behind `HANDOFFS_ENABLED`). Phases 1 and 2 not scheduled." Evidence `90b461fc`, `fed88f5a`.
- **Status**: open

### [2026-10-23] Spec sync: multi-agent-patterns.md §8 (sequence step 1) → RESOLVED — **SUPERSEDED**
- **Decision**: by [2026-11-13] §8 step 1 row (via [2026-11-06]).
- **Reasoning**: Newer text, same line.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-23.md ▸ Spec sync
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes — "1. **Handoffs Phase 0** as specced." (`:235`) with no progress
- **Notes**: → "(PR-0.1 and PR-0.2 merged 2026-10-22; PR-0.3 in review as #1748)."
- **Status**: open

### [2026-10-02] Make the nightly teardown survive an AgentCore Runtime that won't delete → RESOLVED — **SHIPPED**
- **Decision**: `b717c10da` (2026-11-03), from reviews/2026-11-03.md ▸ #2.
- **Reasoning**: Same fix as above; its side effect is the [2026-11-13] escalation.
- **Reviewed in**: reviews/2026-11-13.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-02.md
- **Surface**: CI / scripts
- **Effort × Impact**: L × M
- **Subtracts**: no. Addition, justified because the nightly is the only E2E signal and it has been red since 10-01. The Runtime delete hit `NotStabilized`, and the stack has stayed in `DELETE_FAILED` since.
- **Status**: open. (a) One-off unstick of `nightly-develop-PlatformStack` (ops, no review needed). (b) Delete the Runtime out of band before `delete-stack`, retry and then retain on a Runtime-only `DELETE_FAILED`, and have the deploy step clear a `DELETE_FAILED` predecessor.
- **Status 2026-10-09**: the one-off unstick (a) happened; nightly green 10-03 → 10-09. The durable step (b) is not wired (no `recover` call in `nightly*.yml`). reviews/2026-10-09.md ▸ Retirement Candidates recommends declining (b) and re-opening on the next `DELETE_FAILED`.
- **Status 2026-11-03 (review)**: **re-open condition met.** Nightly run 41291532029 (11-01) failed in Teardown with `DELETE_FAILED` on `RagDataRagAssistantsTable5D0DEB95`, and run 41418111769 (11-02) failed in Deploy PlatformStack because `nightly-develop-PlatformStack` was still `DELETE_FAILED`. Green again on 11-03. reviews/2026-11-03.md ▸ #2.

### [2026-10-16] Take Strands 1.61.1: delete our reasoning projection and the cache-write shim, port voice → RESOLVED — **SHIPPED**
- **Decision**: shipped 2026-10-20 as `961b8f7a` (#1694, strands-agents 1.61.1 + bedrock-agentcore 1.24.2) and `71c24232` (#1683, cache-write shim). `signed_reasoning.py` is gone.
- **Reasoning**: dev-validated per the entry's own status line. The Claude → GPT reasoning half did not unlock (#1698); that is recorded in the entry and not re-proposed.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-16.md ▸ Top 5 #2 (supersedes [2026-10-09] "Take Strands 1.59 with voice ported…"; the voice port is unchanged)
- **Surface**: backend (`pyproject.toml`, `uv.lock`, `apis/shared/models/signed_reasoning.py`, `history_projection.py`, `core/agent_factory.py`, `usage_normalization.py`, `voice_agent.py:42-52`)
- **Effort × Impact**: M × M
- **Subtracts**: yes — `signed_reasoning.py` and the Claude projection from `29b05de1` (upstream #5166 does the same filtering in `BedrockModel._format_bedrock_messages`), the cache-write shim (#4193 has been in our pinned 1.57.2 all along, so this can go **now** without a bump), `_convert_nova_event` and `usage_modality_details()`
- **Unlocks**:
  - #4067: a text block that was silently dropped when a toolUse ended on the same block-stop is fixed
  - ~~reasoning hygiene for Claude → GPT/Nova on Bedrock, which we don't handle today~~ — **this did not ship, and not because anything went wrong.** #5166 lives in `BedrockModel._format_bedrock_messages`, but our GPT models are `BedrockRuntimeResponsesModel` / Mantle (OpenAI-family classes, not `BedrockModel`), so the **Claude → GPT direction never reaches that filter**. Claude → Nova/Llama/Gemma/Mistral *is* covered by `_MODELS_REJECT_REASONING_TEXT`, but no Nova text model is enabled in dev's picker, so it is unexercised there. Closing the GPT half would mean a projection on the OpenAI-family path — real work, not a side effect of the bump, and not currently proposed
  - `MCPClient(meta=...)` (#4660) and #3675 nested interrupt resume
- **Notes**: the caching watch was clear: #4618 has not moved and Bedrock usage is still disjoint at 1.61.1. `TestBidiProviderContract` (10-02) **did half its job**: it caught the `usage_is_cumulative` removal, but nothing caught `ModalityUsage` — that import sits in a `try/except ImportError` and would have flipped `BIDI_AVAILABLE` to False, switching voice off with one INFO line. `TestBidiImportsResolve` now checks every `strands.bidi` symbol we import against the installed SDK's source. 1.58.0 also renamed `BidiUsageEvent.as_dict()` to snake_case, which no test caught either: a live Nova Sonic turn on the unported branch recorded `inputTokens: 0` and priced the session at $0.
- **Status**: shipped 2026-10-20 — `71c24232` (cache-write shim) and `961b8f7a` (the bump, incl. `bedrock-agentcore` 1.24.2). Dev-validated on `78321529`: voice prices non-zero with the speech/text split on separate rate cards (recomputed against the catalog to the cent), cache steady-state `hit` with a stable static prefix after an explained `modelSwitched` miss, GPT-5.6 `cacheWriteInputTokens` priced to `cacheWriteCost`, both switch directions clean. **The reasoning change is a no-op on dev as configured** — a `gpt-5.6-sol` turn and a `claude-sonnet-4-6` turn each persist `['text']` only, because catalog `params` are `{}` and thinking is off unless a user raises effort. That is a configuration fact, not a property of the change: untested, not passed, and prod should be asked the same question rather than assumed to match. Smoke matrix PASS 6 / FAIL 0 / SKIP 9. First-token before/after is recorded in `docs/specs/turn-path-ttft.md` §6E — no evidence the bump moved TTFT, at a detection floor of roughly 500 ms, which is weaker than "unchanged"

### [2026-10-16] Make the resource guard synthesize dev's real flag set, and reclaim headroom before the next feature → RESOLVED — **SHIPPED**
- **Decision**: the guard shipped as `infrastructure/test/platform-ceilings.test.ts` (`48010681`, calibrated in `f1c561a5`); the reclaim shipped as grouped alarms (`ab03038d`), four unread SSM parameters (#1804) and bucket emptying in `destroy.sh` instead of CDK auto-delete (#1808, −15).
- **Reasoning**: dev went from 494 to 449 live resources (research/2026-10-23.md, read-only count). The guard is now updated by each flagged feature (`728e5199` adds `meetingTasks` to the all-on set), which is the behaviour the entry asked for.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-16.md ▸ Top 5 #3; live dev `PlatformStack` count **494 / 500** (2026-10-16); continues the unshipped half of [2026-10-09] "One synth-time budget test for every platform ceiling" (the V2 payload guard shipped in `420b0aad`)
- **Surface**: infrastructure (`infrastructure/test/` — a `platform-ceilings.test.ts` absorbing the `< 465` guard in `observability-dynamodb-alarms.test.ts:132`; a test helper with every opt-in flag on)
- **Effort × Impact**: L × H
- **Subtracts**: yes — replaces a guard that synthesizes default flags (and so passes while dev is 6 from the limit), plus the budget paragraphs at the top of feature tests; then one PR reclaiming about 20 resources (composite or metric-math alarms, merged managed policies, shared EventBridge targets)
- **Unlocks**: the next flagged feature and the V2 retry deploy without a deploy-time failure
- **Notes**: also assert the rendered IAM policy sizes against 6,144 in the same file. Splitting stacks contradicts the single-stack convention; it's flagged for Phil, not proposed.
- **Status**: half shipped 2026-10-20 — the synth-time guard is `infrastructure/test/platform-ceilings.test.ts` (`48010681`), which synthesizes the all-flags-on set and prints both counts. **Still open:** the reclaim PR (about 20 resources). Dev is at 494 of 500, so the next flagged feature has no room until it lands

### [2026-10-09] Make the Gateway MCP client honour the tools/list pagination cursor, and drop tool names over Bedrock's limit → RESOLVED — **SHIPPED**
- **Decision**: shipped in #1681 (`8a7222ec`, 2026-10-20) and #1686 (`3d9f2b2d`): one client per server URL, deterministic duplicate-name skip, the cursor forwarded, and a tool name over Bedrock's 64-character limit left out (named in #1681's commit body).
- **Reasoning**: the entry's last open check (the 64-character drop) is answered by #1681.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-09.md ▸ Top 5 #5 (Claude Code 2.1.295, 2.1.292)
- **Surface**: backend (`integrations/gateway_mcp_client.py:136-160`)
- **Effort × Impact**: L × M
- **Subtracts**: yes — removes the override's swallowed-arguments behaviour that returns page 1's cursor into Strands' uncapped loop
- **Notes**: latent; whether the Gateway paginates today is unverified.
- **Status**: pagination half shipped — `GatewayMCPClient.list_tools_sync` now takes and forwards the cursor (`gateway_mcp_client.py`), with the registration-degrades-gracefully work (#1527: #1681, #1686, dev-validated 2026-10-20). **Check before closing:** the over-64-character name drop
- **Status 2026-10-09 (review)**: **no longer latent in its sibling form.** Issue #1527: duplicate MCP tool names (`whoami` on two servers; one server under two catalog records) fail the whole agent; 5 failed prod scheduled runs on 10-09. reviews/2026-10-09.md ▸ #1 folds this entry and #1527 into one PR: dedupe clients by URL, skip duplicate names deterministically (sorted order, never load-completion order), honour the cursor with a 20-page cap, drop names over 64 characters.
- **Status 2026-10-16 (review)**: not started. #1527 is open with no comments; `gateway_mcp_client.py:140` still calls `super().list_tools_sync()` without its arguments. reviews/2026-10-16.md ▸ #1 (second cycle as the top proposal).

### [2026-10-16] Curate Claude Haiku 5.5 behind the preserved-thinking probe, with a price-tier field or a 100K effective window → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by [2026-10-23] *Take Strands 1.62.0, then curate Claude Haiku 5.5 at a 100K effective window*, which names this entry and carries its 100K-window and price-step notes.
- **Reasoning**: one Haiku 5.5 entry instead of three. Not started in any form: there is still no Haiku 5.5 row in `curated-models.ts`.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-16.md ▸ Top 5 #1 (supersedes the curation half of [2026-10-09] "Run the preserved-thinking compaction probe on Bedrock, then curate Claude Haiku 5.5 behind it"; the probe half carries over unchanged)
- **Surface**: cross-cutting (`curated-models.ts` `CuratedModel` + a new row, the backend cost calculator, model-relative compaction, `backend/scripts/probe_bedrock_cache_point_support.py`)
- **Effort × Impact**: M × H
- **Subtracts**: yes — starts Haiku 4.5's retirement path (never a hard delete); a tier field also meets the [2026-10-03] Astra decision's re-open condition, using the same field
- **Unlocks**: a default ~10× cheaper than Haiku 4.5 below 100K prompt tokens (Price List API: $0.11 / $0.55 Regional), with effort control
- **Notes**: the Price List API carries 20 Haiku 5.5 SKUs in us-west-2. Every bucket costs 5× more above 100K prompt tokens. A row declared at 1M with flat rates, as every other 1M Claude row is, lets compaction run long conversations in the expensive tier, priced at the cheap one. The safe first shape is `maxInputTokens: 100_000`. Regional SKUs imply a `us.anthropic.claude-haiku-5-5` profile the dev SCP allows; invoke it once. Read the model card before trusting the rates. Don't make it the default in the same PR.
- **Status**: open

### [2026-10-09] Run the preserved-thinking compaction probe on Bedrock, then curate Claude Haiku 5.5 behind it → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by [2026-10-23] *Take Strands 1.62.0, then curate Claude Haiku 5.5…*: with Strands #5171 the probe becomes a check of the upstream retry rather than a standing item.
- **Reasoning**: carried four cycles without a dev session; the 10-16 review said to stop carrying it on a fourth miss.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-09.md ▸ Top 5 #1 (supersedes part (a) of [2026-10-02] "Verify compaction and offload on preserved-thinking models")
- **Surface**: cross-cutting (`session/turn_based_session_manager.py`, `session/compaction_summary.py`, `core/model_config.py:132-137`, `curated-models.ts`)
- **Effort × Impact**: M × H
- **Subtracts**: partly — a measured default switch starts Haiku 4.5's retirement path (never a hard delete); the probe itself is an addition, justified because Opus 5.5 is already in prod with the same exposure
- **Unlocks**:
  - a cheaper default (vendor claim ~75% below Haiku 4.5) with 1M context and effort control
  - higher model-relative compaction thresholds for most sessions
- **Notes**: preserved-thinking models 400 by default when anything before a thinking block changes; client-side compaction that keeps recent turns is named as failing. Bedrock enforcement unverified. A Haiku 5.5 row must declare no `thinking` param (it rejects `budget_tokens`). Check for a `us.*` id; the dev SCP blocks `global.*`. Don't flip the default in the curation PR.
- **Status**: open
- **Status 2026-10-09 (review)**: absorbs the Sonnet 5.5 push from the superseded [2026-10-02] entry. Branch `claude/sonnet-5-5-bedrock-dev-e9a13e` (`d708b358`) is still local only, and its cache-read rate is stale: Sonnet 5.5 reads dropped to $0.10/MTok on 10-07; confirm against the Price List API before pushing. reviews/2026-10-09.md ▸ #2 recommends running part (a), the probe, this week regardless of other picks.
- **Status 2026-10-16 (review)**: not run, **third cycle**. The curation half is superseded by [2026-10-16] *Curate Claude Haiku 5.5 … with a price-tier field or a 100K effective window* (#1634): the Price List API now carries Haiku 5.5 with a 5× step above 100K prompt tokens. The probe half stays here. The Sonnet 5.5 branch is still local only.

### [2026-10-23] Spec sync: multi-agent-patterns.md §3, §4.2, §10 (pinned Strands version) → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by [2026-11-03] *Spec sync: multi-agent-patterns.md §3, §4.2 and staleness table* (in #1833), which proposes the same 1.57.2 → 1.61.1 text and adds the 1.63.0 upstream note.
- **Reasoning**: the same three lines (`:57`, `:126`, `:274`), still stale on `develop` today.
- **Reviewed in**: reviews/2026-11-03.md (checked against `origin/develop` and git history)
- **Source**: research/2026-10-23.md ▸ Spec sync
- **Surface**: docs
- **Effort × Impact**: L × L
- **Subtracts**: yes — three "1.57.2" references (`:57`, `:126`, `:274`)
- **Notes**: → 1.61.1 (`961b8f7a`). The §10 trigger fired; re-read §3's tool list against vended `subagent`. Also update the queued [2026-10-16] #3675 row's "our 1.57.2 pin" wording.
- **Status**: open

### [2026-10-16] Authenticate ECR Public pulls in the image build action → RESOLVED — **SHIPPED**
- **Decision**: shipped as #1652 (`103ac5c2`, 2026-10-17). `scripts/build/ecr-public-login.sh` logs Docker in to `public.ecr.aws` with a us-east-1 token before every build in `build-and-push-if-changed.sh` (all ten backend images), and the build retries once on a registry 429.
- **Reasoning**: landed in the build script rather than `.github/actions/build-and-push-image`, which covers the same images. The login is best-effort: a CI role without the permissions warns and pulls anonymously, so a 429 can still recur for a deployment that has not granted them.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-10-16.md ▸ Top 5 #4; Backend Deploy runs 38850758469, 38587486323, 38577145616 (`429 … toomanyrequests: Data limit exceeded` on `public.ecr.aws/docker/library/python:3.13-slim`)
- **Surface**: CI (`.github/actions/build-and-push-image`)
- **Effort × Impact**: L × M
- **Subtracts**: yes — removes manual deploy re-runs, and ends a second registry rate-limit incident (after Docker Hub, `5143d896`) instead of moving to a third registry
- **Notes**: `aws ecr-public get-login-password --region us-east-1 | docker login --username AWS --password-stdin public.ecr.aws` before the build. The deploy role needs `ecr-public:GetAuthorizationToken` and `sts:GetServiceBearerToken`. The alternative is a private-ECR pull-through cache.
- **Status**: open

### [2026-10-02] Re-base the V2 Runtime plan on the published price, land B1, and use CDK's typed `platformVersion` → RESOLVED — **SHIPPED (typed `platformVersion` carried)**
- **Decision**: B1 shipped (#1512), the V2 price is in `docs/specs/agentcore-runtime-v2.md` §1 and the first GB-hours readout in §9 (`0d0381b0`). The only remainder, CDK's typed `platformVersion`, waits on an `aws-cdk-lib` bump (still `2.265.0`; the override is at `inference-agentcore-construct.ts:454`) and is carried as a status line on [2026-09-25] *A/B the V2 AgentCore Runtime in dev*.
- **Reasoning**: the entry's purpose, a go/no-go threshold written down before the A/B, is met, and the A/B entry now owns the V2 decision.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-10-02.md
- **Surface**: infrastructure (+ `scripts/build/deploy-runtime-image-if-changed.sh`, `docs/specs/agentcore-runtime-v2.md`)
- **Effort × Impact**: L × H
- **Subtracts**: yes. The plan's untyped `addPropertyOverride` (`aws-cdk-lib` 2.272.0 types `CfnRuntime.platformVersion`), and the separate [2026-09-04] W5 instance-SKU arithmetic entry (the committed-baseline rate of $0.0132/GB-hour is now published).
- **Unlocks**: a go/no-go threshold written down before the dev A/B. V2 memory is $0.0169/GB-hour against V1's $0.00945 (1.79×), so V2 wins only if billed GB-hours fall below ~56% of V1's. Idle memory is reclaimed after 120 s.
- **Status**: open. Plan step 1 (B1 allow-list) is still not started; it is harmless on V1.
- **Status 2026-10-09**: B1 shipped (#1512), per-env platform version (#1514), B2 idle clock after snapshot restore (#1515). The first dev flip was rolled back on an undocumented 2,560-byte env payload cap (3,007 B; #1516 records it and the §7 refactor plan). Price still not in the spec (`agentcore-runtime-v2.md:39`); `aws-cdk-lib` still 2.265.0. reviews/2026-10-09.md ▸ #8 defers the retry to 2026-10-16, behind the platform-ceilings test and the rollout-switch removals (which free env slots).
- **Status 2026-10-16 (review)**: dev has run on **V2 since 2026-10-10** (Runtime v613/v614; #1535, #1542; prewarm #1543). `agentcore-runtime-v2.md:39` still says "No V2 price" although the pricing page now lists V2 rates; `aws-cdk-lib` still 2.265.0. What remains is the GB-hours readout against the ~56% break-even, which six days of dev data can now answer. reviews/2026-10-16.md ▸ #4.
- **Status 2026-10-16**: the price is now in the spec (`agentcore-runtime-v2.md` §1), checked on the pricing page, in the Price List API and against the rates billed on dev: V2 memory $0.0169 and vCPU $0.1276 (1.79× and 1.43× V1); committed baseline $0.0132 / $0.0997. V2 bills under distinct `Memory-v2` / `vCPU-v2` usage types. The first readout (§9, about 6 days on dev) puts V2 at 0.99× V1's GB-hours per day, and about 2× the Runtime dollars ($0.22 → $0.44/day). Per unit of work it is 0.36–0.63, straddling the 56% break-even. First read: **need more data, leaning no-go on cost alone**. Typed `platformVersion` is still pending a CDK bump.

### [2026-09-16] Document offload epic — attachments are 31% of spend and 26% of the over-100k tail; spawned as a task, with actionable analytics as a first-class deliverable → RESOLVED — **SHIPPED**
- **Decision**: built 2026-09-16 as #1137–#1143 and #1145; two defects fixed in #1147.
- **Reasoning**: the entry already said what remains is measurement, not build, and that measurement is owned by the [2026-09-18] *Document offload — the prod readout* and *recalibrate `PDF_PAGE_TOKEN_ESTIMATE`* entries, which stay open.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: `docs/specs/document-context-offload.md` (Draft, no branch; 7 PRs, PRs 1–3 a unit) + the 2026-09-15 audit cohort split + `docs/specs/document-conversations-cost.md` (31%). The compaction stack deliberately does not touch attachments — a cut cannot fix them, a digest + page-range read can.
- **Surface**: backend — `document_read` tool gated on the session having an attachment (ids kept out of `INJECTED_TOOL_IDS`), `DocumentDigest` at upload on `FileMetadata`, `_strip_document_bytes` → digest + live handle on restore; analytics: `hasDocuments` / `documentTokens` on `MessageMetadata` (the spec's PR-7) plus whatever else makes the cost-effectiveness of the next change *decidable* — per-session attachment tokens vs. answer quality signal, `document_read` call counts and page volumes, digest-vs-full-document turn shares.
- **Effort × Impact**: L × H
- **Subtracts**: partially — retires the contentless restore placeholder (a correctness bug: a returning user's document is silently lost) and the 14% re-upload rate.
- **Status**: **BUILT 2026-09-16** — shipped as PRs #1137–#1143 (+#1145); analytics were pulled forward into PR-1 as asked, and the per-call fields do align with the compaction ledger and `AgentCoreStack/Compaction`. Validated 2026-09-16/17 (41 probes + a live dev clickthrough); two defects found and fixed in #1147. What remains is **measurement, not build** — see the three [2026-09-18] entries at the top of this queue. Original ask, for the record: task chip spawned 2026-09-16 ("Explore document offloading with actionable cost analytics"). Ask of the exploration: sequence PRs 1–3 together as the correctness fix, pull the analytics (PR-7) forward so the cost work (PR-4) is measured from day one, and align the per-call fields with the compaction ledger (#1130) and `AgentCoreStack/Compaction` so one anatomy page explains a session's cost.

### [2026-07-24] Add GPT-5.6 Terra + Luna to the model catalog via the existing Mantle Responses path → RESOLVED — **SHIPPED**
- **Decision**: shipped in `a3ab6cd8` (*curate GPT-5.6 Sol, Terra and Luna (PR-3)*, 2026-09-06); rows at `curated-models.ts:859` (`us.openai.gpt-5.6-terra`) and `:878` (`us.openai.gpt-5.6-luna`).
- **Reasoning**: the paired [2026-07-24] *Multi-provider prompt-caching audit* stays open; it is the half that captures the caching discount.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-07-24.md ▸ Top 5 #2 — GPT-5.6 Sol/Terra/Luna GA on Bedrock via Mantle (confirms last week's flagged-for-verification item) — https://aws.amazon.com/about-aws/whats-new/2026/07/openai-gpt-sol-terra/
- **Surface**: backend / cross-cutting (inference-api model config + admin catalog; `_create_mantle_model` / `ModelProvider.MANTLE`; per-model region routing — Terra/Luna→us-west-2, **Sol→us-east only, gate or omit**; `CountTokensBedrockModel` de-prefix; frontend model picker)
- **Effort × Impact**: L–M × M–H
- **Subtracts**: addition only — justified: rides the built gpt-5.4 `apiMode=responses` wiring (exercises the "dark scaffolding" non-Claude Mantle lane the [2026-07-06] watchlist flagged) + adds a cheaper non-Claude tier
- **Unlocks**: Terra (½ GPT-5.5 cost) as a cheaper agent/default tier + Luna (fast/cheap); explicit-breakpoint Mantle prompt caching at a 90% cached-input discount
- **Status**: open — **new capability story of the week; low-effort because the path exists.** Pair with the caching-audit item below so the discount is captured. Gate Sol on region availability; confirm reasoning/temperature-controls handling on the OpenAI path (don't apply Claude's controls).

### [2026-07-03] Model-settings refresh: reinstate Fable 5 + add Sonnet 5 with temperature-suppression guard → RESOLVED — **SHIPPED IN PART — Fable half not pursued**
- **Decision**: Sonnet 5 shipped (`62b0e54e`, 2026-07-11; row `global.anthropic.claude-sonnet-5`). The temperature-suppression guard was overtaken by per-model `supportedParams` (#203, `c70b4afe`): a row that declares no `temperature` never sends one, and the Sonnet 5 row declares only `max_tokens` and `effort`. Fable 5 was never curated.
- **Reasoning**: three and a half months without a Fable pick, and Fable 5.1 ($10/$50 Global) has since replaced it on Bedrock. If a Fable tier is wanted, file it fresh against 5.1 rather than carrying this entry.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-07-03.md ▸ Top 5 #3 — Fable 5 reinstated (https://aws.amazon.com/blogs/aws/anthropic-claude-fable-5-on-aws-mythos-class-capabilities-with-built-in-safeguards-now-available/); Sonnet 5 GA + promo pricing (https://aws.amazon.com/bedrock/pricing/); ref-repo `NO_TEMPERATURE_MODELS` (commit 35bc3a9).
- **Surface**: cross-cutting (inference-api model config + model-settings admin, `to_bedrock_config`, `CountTokensBedrockModel` de-prefix, frontend model picker)
- **Effort × Impact**: M × M–H
- **Subtracts**: addition only — justified: **un-withdraws the [2026-06-12] Fable 5 item** (revoked mid-June, reinstated July 1) and adds a materially cheaper capable tier (Sonnet 5 $2/$10 promo through Aug 31 vs. Opus 4.8)
- **Unlocks**: Fable 5 harness tier above Opus 4.8; Sonnet 5 as a cheaper default/agent tier
- **Status**: open — **the temperature-suppression guard is a prerequisite, not optional**: Sonnet 5 rejects `temperature` on ConverseStream. Fable 5 is US inference profile only (Global unstable).

### [2026-05-22] Opus 4.7 `temperature`-omission guard → RESOLVED — **OVERTAKEN**
- **Decision**: overtaken by per-model `supportedParams` (#203, `c70b4afe`). The Opus 4.7 row (`curated-models.ts:216`) declares only `max_tokens` and `effort`, so `temperature` is never sent to it.
- **Reasoning**: the entry already said it was subsumed by the [2026-07-03] guard, which resolves the same way.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-05-22.md ▸ Top 5 #4 — ref-repo commit `9385454`
- **Surface**: backend (provider-translation chokepoint — same site as `_shape_thinking_value` / #329 / #331)
- **Effort × Impact**: L × M
- **Subtracts**: no — defensive; Opus 4.7 rejects `temperature` on extended-thinking turns
- **Status**: open — **subsumed by the [2026-07-03] model-settings per-model temperature-suppression guard** (same `to_bedrock_config` chokepoint; Sonnet 5 has the same rejection). Ship as one guard covering both. Reviewed reviews/2026-07-03.md ▸ Proposal #3.

### [2026-05-29] Migrate inference-api model config Opus 4.7 → 4.8 → RESOLVED — **OVERTAKEN**
- **Decision**: overtaken. No Opus 4.8 row was ever curated; Opus 5.5 was (#1358, `f3c90799`), and the default model is now the catalog's `isDefault` row, not inference-api config.
- **Reasoning**: the top Claude tier moved two versions past 4.8. Opus 4.7 stays curated (`curated-models.ts:216`), and its retirement follows the never-hard-delete rule.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-05-29.md ▸ Top 5 #1 — Claude Opus 4.8 on Bedrock (May 28)
- **Surface**: backend (model config in `inference_api`) + admin model catalog + the `_shape_thinking_value` / `temperature` provider-translation path
- **Effort × Impact**: M × H
- **Subtracts**: partial — Opus 4.8's system-in-`messages` caching allowance simplifies the #269 caching wiring (system no longer must sit strictly outside `messages` to preserve cache)
- **Unlocks**: fewer-step tool turns (lower per-turn cost), best-in-class computer-use, ~4× fewer code-flaw pass-throughs, the `effort` compute-depth knob
- **Status**: open — verify Bedrock region availability (us-east-1 ✓) and the 4.8 context window on the model card before flipping the pin; confirm the beta.27 Opus-4.7 thinking/`temperature` handling still applies

### [2026-06-05] De-risk #419 (admin-managed Gateway target registration) against the new AWS auth-code-flow + BYO-secrets references → RESOLVED — **SHIPPED**
- **Decision**: #419 closed as completed 2026-09-21: admin-managed Gateway MCP target registration shipped in 1.0.0 (backend #450, #452, #453).
- **Reasoning**: the feature this entry meant to de-risk exists. BYO Secrets Manager for OAuth client secrets was never adopted; if it is wanted, file it as its own item.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-06-05.md ▸ Top 5 #5 — AWS "secure OAuth auth-code flow with Gateway + MCP clients" + AgentCore Identity BYO Secrets Manager (both June 1) + internal issue #419
- **Surface**: infrastructure (Gateway target CRUD / `gateway_target_*`) + backend (`apis/shared/oauth/agentcore_identity.py` OAuth provider wiring + token-vault customParameters) + frontend (admin registration UI)
- **Effort × Impact**: H × H
- **Subtracts**: partial — BYO Secrets Manager lets us own/govern OAuth client secrets (CMK, tagging) instead of service-managed storage
- **Unlocks**: admins register external MCP servers (protocol=mcp) without code changes — net-new admin surface, now blueprinted by AWS
- **Status**: open — strategic; the AWS references materially de-risk an already-filed feature

### [2026-05-15] Investigate inference-api deploy — new images reach ECR but Runtime isn't rolled (issue #288) → RESOLVED — **SHIPPED**
- **Decision**: #288 closed as completed 2026-09-23. The old `scripts/stack-inference-api/deploy.sh` path is gone; the inference-api deploy runs `scripts/build/deploy-runtime-image-one.sh` → `deploy-runtime-image-if-changed.sh`, which updates the Runtime directly.
- **Reasoning**: the broken path no longer exists, and B1 (#1512) proved it on a live V2 image roll.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: reviews/2026-05-15.md ▸ Proposal #10 (new from internal friction, issue #288 May 12). Pairs with the 1.6.4 → 1.9.1 bump (same SDK package owns `update_agent_runtime`).
- **Surface**: cross-cutting — `.github/workflows/deploy-inference-api.yml` + bedrock-agentcore SDK `update_agent_runtime` call shape
- **Effort × Impact**: L-M × M-H
- **Subtracts**: possibly — removes the manual-redeploy band-aid that's been the workaround
- **Status**: open — surfaced in reviews/2026-05-15.md ▸ Proposal #10 (Ship — recommended ship-first); no decision logged yet. **Friction intensifying**: 6+ "Deploy Inference API" failures May 15–17; a new "Deploy App API" failure cluster (8× May 16–17) may share a root cause.

### [2026-09-18] Defer external MCP tool discovery to session scope — and add the sidebar conversation search while in the SPA → RESOLVED — **OVERTAKEN**
- **Decision**: (b) shipped as its own epic: conversation search, default-on since #1506 (2026-10-08), sidebar button at `sidenav.html:14-24`. (a) was never built. #1406 (`a9488794`) pre-flights an agent's external MCP servers concurrently instead, and the #1408 dev readout took cold `tools.mcp` from 21.5 s to 2.3 s.
- **Reasoning**: follows reviews/2026-10-09.md ▸ Carried Over, which recommended declining (a) and resolving the entry. With `rag` (~1.4 s) now the larger first-turn stage, lazy discovery would buy little latency and would put the session-scoped `toolConfig` constraint at risk.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-09-18.md ▸ Idea #5 — https://github.com/aws-samples/sample-strands-agent-with-agentcore/pull/294 (lazy loaders; measured "Starting" 10.417s → 4.081s, follow-up 7.377s → 1.117s) and PR #296 (sidebar search); corroborated by opencode #49276 and #49387
- **Surface**: backend (`agents/main_agent/base_agent.py:478` `_build_filtered_tools`, `integrations/external_integration.py`, `gateway_integration.py`) + frontend (`components/sidenav/components/session-list/session-list.{ts,html}`)
- **Effort × Impact**: M × M–H
- **Subtracts**: yes — the eager load of every enabled external MCP client at agent build, on every agent construction
- **Unlocks**:
  - Their measured **60–85% first-token latency cut** on new and follow-up conversations
  - A conversation-search affordance we have **none** of today — `session-list.ts` groups by date with no filter at all — at **zero token cost** (a pure client-side filter over already-loaded titles)
- **Notes**: ⚠️ **Session-scoped only — never turn-scoped.** Their implementation goes further: their new base prompt tells the model *"available tools may change between turns within the same conversation"*, accepting a `toolConfig` that varies per turn. For us that is a `toolConfigHash` rewrite at 1.25× base input over a 30k–150k prefix **every turn** — the latency win would be paid back many times in cache writes. Defer discovery only for tools **not in this session's `enabled_tools`**, a set that is stable for the session. ⚠️ Also confirm we make no equivalent keep-alive/warm-up call when an `@`-mention builds a second `Agent` (opencode #49387 found exactly that cost per subagent). ⚠️ Their module-global → per-agent registry fix is the same bug class as our "never cache session state on an agent instance" rule — read it before touching this code. ⚠️ The two halves are independent; the SPA search can ship alone.
- **Status**: open
- **Status 2026-10-09** (revisit date reached): (b) **superseded**. Conversation search shipped as its own epic (PR-2a → PR-4b) and is default-on (#1506). (a): the #1406 dev readout (#1408) took cold `tools.mcp` from 21.5 s to 2.3 s, and `rag` (~1.4 s) is now the larger first-turn stage. reviews/2026-10-09.md ▸ Carried Over recommends declining (a) and resolving the entry.

### [2026-09-04] Instrument the missing quality axis — per-message response feedback → RESOLVED — **SHIPPED (core)**
- **Decision**: thumbs on assistant messages and the content-free `F#` row joined to cost rows shipped in #1142 (2026-09-17). Retry-with-correction followed in `c7dda9bf`, eval sampling in #1148, the fleet view in #1152 and #1153, and the reason split on the cost profile in `cbd12d00`. In code: `message-actions.component.ts:68`.
- **Reasoning**: what remains (author and marketplace surfaces, an abandonment signal, a sampler schedule) is tracked in `docs/specs/response-feedback.md` §13, which is the right owner for it now.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: conversation with Phil, 2026-09-04 — **not** from a research scan. Spec written the same day: `docs/specs/response-feedback.md`. Revives the two long-dormant `# feedback: Optional[Feedback] = None` placeholders at `apis/shared/sessions/models.py:645` and `apis/app_api/messages/models.py:132`.
- **Surface**: backend — `apis/shared/sessions/metadata.py` (a third `F#` SK prefix beside `C#`/`D#`), `apis/app_api/sessions/routes.py` (per the inference-api boundary rule), `admin/costs/routes.py:183` (third leg of the anatomy query); frontend — `message-actions.component.ts` (the existing Copy/Continue rail)
- **Effort × Impact**: M × H — PR-1 is small; the impact is that it is the **only** proposed instrument for a dimension we currently cannot measure at all
- **Subtracts**: no — this is additive, and the entry should be ranked knowing that. What it removes is an *epistemic* gap, not code: two commented-out placeholders become real, and "quality wins when it conflicts with cost" stops being unfalsifiable.
- **Unlocks**:
  - **The counterweight the cost roadmap has never had.** Every `C#` row carries model id, `cacheStatus`, `agentSwitched`, compaction state and cost. Nothing carries an outcome. W1–W5 has optimised cost against an asserted quality constant; a down-thumb rate joined to those same dimensions is the first evidence that compaction, a model downgrade, or the `@`-mention history fork costs anything besides dollars.
  - **Affordable evaluation.** The Evaluations spike proved `EvaluationClient.run()` works end-to-end on real dev conversations with 16 built-in evaluators and deterministic session correlation (`runtime_session_id_for()`, `harness/runner.py:63`) — but judging is per-trace and cannot run fleet-wide. Human-marked failures are the sampling queue that makes it payable, and the fixed reason set routes each bucket to the right evaluator.
  - **`Builtin.SkillSelectionAccuracy` / `SkillInstructionFollowing`** (queued 2026-08-28) become affordable for the same reason — the Skills v2 epic's unmeasured failure mode gets a pre-filter.
  - **A rework rate in dollars** — down-thumbed turn cost plus the retries after it — which denominates quality in the unit the existing dashboards already speak.
  - **Marketplace ranking and version-regression alarm** per published `AgentVersion`, giving the §8 rollback path its first automated trigger.
- **Status**: open — three things a reviewer should weigh before ranking. **(1) The thesis is deliberately narrow:** feedback is a *sampler and a label*, never a metric. The spec makes "no single-number quality score field exists to be quoted" a structural rule (§9), because a raw rate over a self-selected ~3% is noise and will be misread the first time it reaches a slide. **(2) The consequence is load-bearing, not a nicety.** A thumb with no visible effect decays to a zero response rate within weeks, at which point every downstream phase is starved. PR-1 therefore ships retry-with-correction *with* the button or does not ship — this is the one place the phasing cannot be trimmed for scope. **(3) It must not merge with the D15 agent-report channel**, which already exists and is a different object (agent-scoped, free-text, moderation-queued, `suggestion` folded in on purpose). The down-thumb sheet hands off to that dialog; it does not grow a second queue. ⚠️ Two accuracy notes carried from the write-up: feedback is a **side-channel DynamoDB write** that never touches conversation history or `toolConfig` — a design putting it on the message object is a prompt-cache buster and is rejected in the spec; and any LLM-judged classification runs **offline in batch** over persisted turns, never as an inline per-turn call. ⚠️ `is_preview_session` guards the `D#` write (`metadata.py:156`) but **not** the `C#` cost write — the two prefixes already disagree, so `F#` needs a deliberate rule rather than a copied neighbour. Phase 6 (preference data for the existing `fine_tuning` domain) is **policy-gated and explicitly out of scope** — a consent decision at the identity-claim level, not an engineering one.

### [2026-06-19] Ship the interactive context-breakdown badge (Cursor + LibreChat convergence) → RESOLVED — **SHIPPED**
- **Decision**: shipped as #1296 (2026-09-25): a context meter with an itemized system / skills / memory / tools / messages panel on hover, tap or press (`context-meter.component.ts:123`). Follow-ups in #1298.
- **Reasoning**: the 'how to trim it' actions named under Unlocks were not built; the panel only notes that older messages get summarized. File those separately if they're wanted.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-06-19.md ▸ Top 5 #5 — LibreChat v0.8.7-rc1 real-time context gauge + Cursor Context Usage Report (2026-06-05) + internal PR #433. **Reinforces** the [2026-06-05] "make the context-breakdown badge interactive" item with a second independent product datapoint.
- **Surface**: frontend (context-breakdown badge component in `frontend/ai.client/src/app/session/`)
- **Effort × Impact**: M × M
- **Subtracts**: no — addition; lands on a surface we shipped and reuses `contextBreakdown` already on the final `metadata` event
- **Unlocks**: user-facing context-cost transparency + an actionable "what's eating context / how to trim it" follow-up
- **Status**: open — presentation-layer only (no backend change). Consolidated the superseded [2026-06-05] Cursor-only entry into this item. Lower priority than the [2026-07-03] reliability/model cluster. Reviewed reviews/2026-07-03.md ▸ below-cap (defer 1 week).

### [2026-05-29] Compaction summary prompt: preserve standing/sensitive user instructions → RESOLVED — **SHIPPED**
- **Decision**: the bounded-summary prompt (`667d43c4`) keeps standing instructions first and quotes them (`compaction_summary.py:99`). Extract-then-compress (#1335, `7388bcae`; default-on in #1355, `f4a19584`) copies them verbatim under a `STANDING INSTRUCTIONS:` heading (`:119`).
- **Reasoning**: both halves of the ask, preservation and not paraphrasing sensitive constraints away, are in the prompt now.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-05-29.md ▸ Top 5 #4 — Claude Code v2.1.152 compaction-prompt change (~May 26)
- **Surface**: backend (`TurnBasedSessionManager` summarization prompt)
- **Effort × Impact**: L × M
- **Subtracts**: no — defensive/quality
- **Status**: open — cheap; dovetails with the `compaction` SSE event

### [2026-05-10] Audit `BedrockModel.stream` cancellation path against Strands #2266 → RESOLVED — **OVERTAKEN**
- **Decision**: fixed upstream. strands-agents/sdk-python#2266 closed as completed 2026-06-23 by #2916, which adds `_suppress_task_exception` (`strands/models/bedrock.py:84`, attached at `:1399`); our `strands-agents==1.57.2` pin carries it.
- **Reasoning**: the leak the audit was meant to find can't occur on our pin, so no local audit is needed.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **Source**: research/2026-05-10.md ▸ Top 6 #4
- **Surface**: backend
- **Effort × Impact**: L × M-H
- **Subtracts**: no — defensive (SSE-disconnect path is hot)
- **Status**: open — surfaced in reviews/2026-05-15.md ▸ Proposal #8 (Ship); no decision logged yet

### [2026-09-04] Close the `ActiveSessionCount` alarm item — the metric now exists — and scope instance-based Runtime against W5 → RESOLVED — **SHIPPED (1) / OVERTAKEN (2)**
- **Decision**: (1) the alarm shipped in #1051 (`3ea10727`; `ai-path-alarms-construct.ts:311`). (2) was overtaken by Runtime V2: `agentcore-runtime-v2.md` holds the instance-SKU arithmetic for V2 pricing, and reviews/2026-10-02.md and 2026-10-16.md fold it into the V2 thread.
- **Reasoning**: the V2 A/B entry ([2026-09-25]) owns the Runtime cost decision now, with the published V2 and committed-baseline rates.
- **Reviewed in**: queue cleanup 2026-10-19 (checked against `origin/develop`, git history and issue state)
- **✅ PARTIALLY SHIPPED 2026-09-18** — part **(1) is DONE**: [#1051](https://github.com/Boise-State-Development/agentcore-public-stack/pull/1051) wires the concurrent-Runtime-session alarm through `AlarmFactory`, and it was sized against evidence rather than a guess — `config.ts:481` records it as *"Measured against 7 days of real prod `ActiveSessionCount` (2026-09-04..11)"*. **Still open: part (2)**, the instance-based Runtime arithmetic against W5 — 889 `Runtime:Instance-based:*:Management-Hours` SKUs vs consumption rates, crossover at our measured 18–50 min microVM lifetimes. **Fifth month with no proposal against the largest share of the bill** (Runtime memory, 73% of the AICC bill); reviews/2026-09-18 recommends doing the paragraph or declining W5 as a kaizen lane.
- **Source**: research/2026-09-04.md ▸ Top 5 #5 — AWS Price List API (`AmazonBedrockAgentCore` us-west-2: **889 new `Runtime:Instance-based:<type>:Management-Hours` SKUs** in the 2026-09-01 republish) + https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/release-notes.html. **Unblocks the [2026-07-10] `ActiveSessionCount` entry** — merge them at review.
- **Surface**: infrastructure — `lib/constructs/observability/` (the `AlarmFactory` that #910 made the only sanctioned path), the AgentCore Runtime construct; plus W5 in `project_cost_effectiveness_roadmap.md`
- **Effort × Impact**: L (alarm) + M (W5 scope) × M–H
- **Subtracts**: yes — the `/ping` access-log as our runtime-lifetime instrument, a proxy adopted because no real metric existed. A real one now does.
- **Unlocks**: the **first new lever on W5 since it was named.** Every prior cost win has been on the token side; Runtime memory is **73% of the AICC bill** and there is now a purchasable alternative to the consumption model.
- **Status**: open — two deliberately different-sized parts. **(1, Low)** Wire the alarm: the 2026-07-10 entry was blocked on the metric not existing, and `AWS/Bedrock-AgentCore` now publishes `ActiveSessionCount` once per minute for Runtime and built-in tools; it routes to `{prefix}-alarms` as a consequence of going through `AlarmFactory`. **(2, Med)** Scope instance-based Runtime: 889 SKUs across c5/c6i/m5/m6i/m7i/r5/g5 families (`m5.large $0.01152/hr`, `c6i.xlarge $0.0204/hr`, `g5.xlarge $0.078468/hr`) against unchanged consumption rates of `$0.0895/vCPU-hr` + `$0.00945/GB-hr`. The question is the crossover at our measured microVM lifetimes (18–50 min post-#827) and session concurrency — arithmetic against numbers we already have, not a build. ⚠️ The ~12% management-fee-to-EC2 ratio was **derived** in this scan, not published; verify EC2 base rates before building a case on it.

### [2026-10-09] Take Strands 1.59 with voice ported to the new Bidi usage shape, and delete our Nova speech/text split → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by [2026-10-16] *Take Strands 1.61.1: delete our reasoning projection and the cache-write shim, port voice* (added by the research scan, #1634). The voice port is unchanged; the target is now 1.61.1, and the cache-write shim can go without a bump (#4193 is already in 1.57.2).
- **Reasoning**: not started in its cycle; three Strands releases later the same work also retires `signed_reasoning.py` (upstream #5166). Part (a), the silent voice-off guard, is covered by the 10-02 `TestBidiProviderContract`.
- **Reviewed in**: reviews/2026-10-09.md ▸ #4; reviews/2026-10-16.md ▸ scorecard
- **Source**: research/2026-10-09.md ▸ Top 5 #2
- **Surface**: backend (`pyproject.toml`, `voice_agent.py:42-48,542,600`, `voice_routes.py:222,277`, `usage_normalization.py`)
- **Effort × Impact**: M × M
- **Subtracts**: yes — `_convert_nova_event`, `usage_modality_details()`, the cache-write shim in `usage_normalization.py`, and the silent voice-off failure class (add a test that fails when `BIDI_AVAILABLE` is False)
- **Unlocks**: #4499 (no hang on MCP drop mid-tool-call), #4813/#4603 (Bidi session save + snapshots), #3675 (nested interrupt resume)
- **Notes**: 1.58.0 removed `ModalityUsage`, which `voice_agent.py:45` imports inside an `except ImportError` → voice turns off silently on bump. #4618 has not shipped; Bedrock usage is still disjoint at 1.59.0.
- **Status**: open

### [2026-10-09] One synth-time budget test for every platform ceiling (IAM policy size, Runtime env count + V2 payload, stack resources) → RESOLVED — **SHIPPED IN PART, rest SUPERSEDED**
- **Decision**: the V2 env payload half shipped (`420b0aad`, `runtime-environment-payload-guard.test.ts`; derived names `4666721a`). The resource and IAM-size halves continue in [2026-10-16] *Make the resource guard synthesize dev's real flag set, and reclaim headroom* (#1634).
- **Reasoning**: dev went from 460 to 494 / 500 resources in a week while the default-flags `< 465` guard stayed green, so the remaining half is now about which configuration the guard synthesizes, not only where it lives.
- **Reviewed in**: reviews/2026-10-09.md ▸ #3; reviews/2026-10-16.md ▸ scorecard
- **Source**: research/2026-10-09.md ▸ Top 5 #3; Platform Stack failure 10-08 (`PolicySize: 6144`); V2 rollback 10-09 (3,007 / 2,560 B)
- **Surface**: infrastructure (`infrastructure/test/`)
- **Effort × Impact**: L × H
- **Subtracts**: yes — folds the per-grant size tests and the hand counts kept in notes into one CI output; it is the V2 plan's §7.5 payload guard, widened
- **Unlocks**: the V2 retry with a measured margin; PR-time headroom instead of deploy-time rollbacks
- **Status**: open

### [2026-10-02] Verify compaction and offload on preserved-thinking models (Opus 5.5), then push the stranded Sonnet 5.5 curation → RESOLVED — **SUPERSEDED**
- **Decision**: superseded by [2026-10-09] *Run the preserved-thinking compaction probe on Bedrock, then curate Claude Haiku 5.5 behind it*, which carries part (a) (the probe, now also the gate on Haiku 5.5) and the Sonnet 5.5 push (with the cache read corrected to $0.10/MTok).
- **Reasoning**: not started in two cycles; Haiku 5.5 (10-07) and the now fully documented preserved-thinking rule widened it from an Opus check into the gate on a default-model change. Parts (b) (forced `tool_choice` grep) and (d) (`maxInputTokens` on OpenAI rows) travel with the probe session.
- **Reviewed in**: reviews/2026-10-02.md ▸ #2; reviews/2026-10-09.md ▸ #2
- **Source**: research/2026-10-02.md
- **Surface**: backend + frontend
- **Effort × Impact**: L × H
- **Subtracts**: no. Addition, justified because it is a correctness check on a model already curated in prod. The cookbook (bf24d45) says rewriting or compacting history on preserved-thinking models invalidates later thinking blocks and can get the next request rejected. Opus 5.5 also returns 400 on forced `tool_choice`.
- **Status**: open. The Sonnet 5.5 curation (`d708b358`, 09-29) exists only on an unpushed local worktree branch. Check it against the 5.5 breaking changes (`between_tools`, recalibrated effort) before opening a PR.

### [2026-09-18] Reverse the Astra decision — register at the full 1M window and make the price tier its own catalog field → RESOLVED — **DECLINED as scoped**
- **Decision**: declined and logged (`decisions.md` [2026-10-03]).
- **Reasoning**: `maxInputTokens: 272_000` is load-bearing pricing while `CuratedModel` holds one rate per bucket; lifting it opens AWS's second price card (2× input, 1.5× output) and under-charges every long turn. Re-open only alongside a per-tier rate field.
- **Reviewed in**: reviews/2026-09-25.md ▸ Retirement Candidates; reviews/2026-10-02.md ▸ Carried Over

### [2026-07-03] Evaluate gateway-level Guardrails (AgentCore Policy) vs. in-agent #480 → RESOLVED — **DECLINED as a kaizen item**
- **Decision**: declined and logged (`decisions.md` [2026-10-03]), together with the [2026-06-19] entry it folded into. Issue #480 stays open as product backlog.
- **Reasoning**: in-agent vs. gateway-level is a product decision on #480, not a weekly improvement; eight carries without a surface.
- **Reviewed in**: reviews/2026-09-25.md and reviews/2026-10-02.md ▸ Carried Over

### [2026-06-19] Wire configurable Bedrock Guardrails (issue #480) → RESOLVED — **DECLINED as a kaizen item**
- **Decision**: declined and logged (`decisions.md` [2026-10-03]). Issue #480 stays open as product backlog.
- **Reasoning**: eight carries without a surface anyone picked up. Guardrails returns as product work on #480, not as a queue entry.
- **Reviewed in**: reviews/2026-09-25.md and reviews/2026-10-02.md ▸ Carried Over

### [2026-06-05] Bump `docling` past the 2.81.0 content-sniffing defect → close #405 (`.txt` uploads fail) → RESOLVED — **DECLINED as a kaizen item**
- **Decision**: declined and logged (`decisions.md` [2026-10-03]). Issue #405 stays open as product backlog.
- **Reasoning**: the queue is not where a backlog bug gets picked up; eight carries proved it. The bump itself is still welcome as a PR-sized slice (`requirements.lock` still pins `docling==2.81.0`), and the decision says so.
- **Reviewed in**: reviews/2026-09-25.md and reviews/2026-10-02.md ▸ Carried Over

### [2026-09-25] Treat any non-`end_turn` stop reason as a failed side-channel call → RESOLVED — **SHIPPED**
- **Decision**: Ship (reviews/2026-09-25.md ▸ #2).
- **Reasoning**: #1368 (`7f1e8fd4`, 2026-09-27) accepts only `end_turn` in `compaction_summary.py` and `tool_summaries/summarizer.py`; any other stop reason returns `None` and the existing fallbacks run.
- **Reviewed in**: reviews/2026-10-02.md (scorecard).

### [2026-09-25] Guard Stop against a turn that already finished → RESOLVED — **SHIPPED**
- **Decision**: Ship (reviews/2026-09-25.md ▸ #3).
- **Reasoning**: #1366 (`41dd4471`) gates `cancelChatRequest` on the parser's completion state and deletes the caller-less `isStreamCompleteFor()`; #1370 (`5956eb20`) applies the same rule to the page-hide path. Both 2026-09-27.
- **Reviewed in**: reviews/2026-10-02.md (scorecard).

### [2026-09-25] Strands 1.57 + `bedrock-agentcore` 1.23.1 + boto — one paired bump → RESOLVED — **SHIPPED**
- **Decision**: Ship (reviews/2026-09-25.md ▸ #4).
- **Reasoning**: #1367 merged 2026-10-02 at strands **1.57.2** / bedrock-agentcore **1.24.0** / boto **1.43.103** (lock `mcp` 1.30.0, still `<2` by declared constraint). The two guard rails are tests in `tests/supply_chain/test_strands_agentcore_pairing.py`. Voice was ported to the graduated `strands.bidi` API behind an unchanged WebSocket contract and off `BidiAgent(session_manager=)`. Dev validation of a text turn and a voice turn is pending (reviews/2026-10-02.md ▸ #7).
- **Reviewed in**: reviews/2026-10-02.md (scorecard).

### [2026-10-02] Land #1367 now at strands 1.57.1 / agentcore 1.24.0; take strands 1.57.2 as its own PR → RESOLVED — **SUPERSEDED**
- **Decision**: Superseded by events the same morning: #1367 merged at 1.57.2 with the voice change already in it.
- **Reasoning**: research/2026-10-02.md read #1367 as `CONFLICTING` at 1.57.1; it was rebased and merged at 09:39 MT. Of this entry's PR B, the `strands.bidi` import and the `session_manager` removal are done; the `usage_normalization.py` cache-write recovery deletion carries as reviews/2026-10-02.md ▸ Proposal #7.
- **Reviewed in**: reviews/2026-10-02.md.

### [2026-09-21] Build the quality-veto harness — scoped, and smaller than both specs assume → RESOLVED — **SHIPPED (slice 1) and run**
- **Decision**: Build slice 1 (reviews/2026-09-18.md ▸ #3 deferred the harness to 2026-10-02; it shipped before the date).
- **Reasoning**: `56f9bc0b` (offline harness, slice 1), `291a55c8` (the veto ran: the cut passes, the compression fails), `3fdc05ae` (summarizer screening), `d28f90fc` (extract-then-compress clears the veto). The compaction waiver's trigger 1 fired and the stack passed; extract-then-compress then shipped default-on (#1355). Slices 2 and 3 (the live-path offload veto, the judged families) stay described in `scoping/2026-09-21-quality-veto-harness.md` and the document-offload waiver stands.
- **Reviewed in**: reviews/2026-10-02.md (Carried Over).

### [2026-09-18] Merge #1147 — two fixes and the offload epic's measurement plan → RESOLVED — **SHIPPED**
- **Decision**: Ship (reviews/2026-09-18.md ▸ #1).
- **Reasoning**: #1147 merged 2026-09-18 with the PDF-aware `documentTokens` fix and `DOCUMENT_READ_ENABLED` coupling; the ReDoS bound (`71b0fdfb`) rode it and #1162 refined the budget. Its three `[2026-09-18]` measurement entries stay open as the authoritative follow-ups.
- **Reviewed in**: reviews/2026-09-25.md (scorecard).

### [2026-09-18] Tests made real authenticated AWS calls; fail-open hid it → RESOLVED — **SHIPPED**
- **Decision**: Done (`76bedf01`, `f15b2370`).
- **Reasoning**: unconditional socket guard in `tests/conftest.py`, quarantine list deleted, 17 files fixed, suite 8:02 from ~14–16 min. The entry had been left in Open marked ✅ CLOSED.
- **Reviewed in**: reviews/2026-09-25.md.

### [2026-09-18] Document offload — rollout percent → RESOLVED — **ACCEPTED at 100%**
- **Decision**: Keep `DOCUMENT_OFFLOAD_ROLLOUT_PERCENT=100`; measure PR-4 by counting `document_offload` events instead of arms.
- **Reasoning**: adopted in reviews/2026-09-18.md ▸ #1 (the correction section): the percent gates only the live offload and slice ageing, never PRs 1–3, so it was never a control arm. What 100% gives up (clean PR-3/PR-4 separation if PR-4 fires often) is accepted as a recorded decision. The prod readout entry stays open.
- **Reviewed in**: reviews/2026-09-18.md; moved in reviews/2026-09-25.md.

### [2026-09-18] Make the Strands 1.56.0 bump a paired pin with `bedrock-agentcore>=1.23.1` → RESOLVED — **SUPERSEDED**
- **Decision**: Superseded by the [2026-09-25] "Strands 1.57 + `bedrock-agentcore` 1.23.1 + boto — one paired bump" entry (research/2026-09-25.md ▸ Top 5 #4).
- **Reasoning**: 1.57.0 shipped 2026-09-22 and is non-breaking for us; the 1.56 target is stale. **Carried forward, not dropped**: this entry's two guard rails — assert the strands ≥1.56 ⇔ agentcore ≥1.23.1 pairing, and assert `mcp<2` is held by a declared constraint rather than incidentally by `idna` — as supply-chain tests in the same PR (reviews/2026-09-25.md ▸ Proposal #4). The Bidi-event deletion / 30 s init-timeout 502 warning and the three 1.56 deltas to read first (`Generic` `SessionManager`, unwrapped `InterruptException`, positional `agent_metadata`) all still apply to 1.57.
- **Reviewed in**: reviews/2026-09-25.md.

### [2026-07-19] Spike: ContextOffloader adoption (ingestion-time tool-result offload → S3) → RESOLVED — **ADOPTED** as compaction PR-4
- **Source**: Phil-initiated (PR #697 follow-up) — strands 1.48.0 ships `ContextOffloader` as a vended plugin (`strands/vended_plugins/context_offloader/`): hooks `AfterToolCallEvent`, token-gates results (default 2,500 via `model.count_tokens`), stores oversized blocks, rewrites to preview + reference, registers `retrieve_offloaded_content`. Relates to long-open issue #266 (large tool-result offload).
- **Surface**: backend (`agent_factory.py` — `plugins=` already plumbed; a custom S3 `Storage` backend is the real build — the plugin ships InMemory/File only, and references must survive AgentCore Runtime restores across turns)
- **Effort × Impact**: M–H × M–H (payoff directly measurable by the PR #697 cache/cost metrics)
- **Subtracts**: partial — bounds MCP/tool payload growth at the source instead of relying solely on reactive below-anchor truncation in `TurnBasedSessionManager` (which stays for legacy history)
- **Status**: **ADOPTED 2026-09-15** as compaction PR-4 (branch `feature/compaction-offload-escalation`, stacked on #1129; spec `compaction-model-relative-thresholds.md` §3.6). Gotchas as resolved: (1) `evict_after_cycles=None`, expiry via a 90-day S3 lifecycle rule on `compaction-offload/`; (2) a chars/4 pre-filter skips CountTokens for results under half the gate, and `CountTokensBedrockModel` already de-prefixes `us.*`; (3) `retrieve_offloaded_content` lands once in the tool list; (4) the preview is plain text in the tool result. Original entry: spike before commitment; four known gotchas: (1) `evict_after_cycles=20` runs on `BeforeModelCallEvent` and touches *prior* messages — potential byte-stability cache-buster, verify semantics or set `None` and expire via S3 lifecycle; (2) `model.count_tokens` per tool result adds latency, and Bedrock CountTokens rejects `us.*` inference-profile ids (de-prefix precedent in context attribution); (3) adoption flips `toolConfigHash` once (expected; the new tool must land in the deterministically-ordered tool list); (4) check SPA tool-result rendering against placeholder content.
- **Decision**: resolved by outcome — the entry's own status said **ADOPTED 2026-09-15** while it sat in `## Open`. Same shape as the 2026-08-14 hygiene finding; moved on this pass.
- **Reviewed in**: queue hygiene, 2026-09-21. Superseded going forward by the [2026-09-21] standing watch on the wider `ContextManager`, which covers the rest of the stack this spike only sampled.

### [2026-09-18] Two quality vetoes are unrun while both stacks' defaults are live + [2026-09-16] Compaction stack — run the quality-veto eval BEFORE the new defaults reach prod → RESOLVED — **WAIVED IN WRITING**, both specs
- **Decision**: the entry's own stated fallback, taken deliberately: *"the honest fallback is recording the waiver, not silence — a gate documented as waived tells the next reader what happened; a gate merely unrun reads as passed."* The two entries are resolved together because they are the same finding at two sites.
- **Reasoning**: the window closed before either could be run — **1.23.0 carried both stacks to prod on 2026-09-20**, so there is no longer a default change to gate. The cheap fallback was then measured (see the [2026-09-21] entry above) and found to have no substrate: 1 thumb in prod, 1 in dev, against a floor of 20 per arm across three document arms. Waivers now head `compaction-model-relative-thresholds.md` §5 and `document-offload-evaluation.md` §2, with a pointer from §4.2 noting the epic entered that rule's own **"Ship"** state without the quality leg. Each states what shipped anyway, why the veto was waived rather than run, that **nobody has looked** and a regression would currently be invisible, and three triggers that delete the waiver rather than amend it. ⚠️ Both carry the explicit prohibition on reopening by lowering `FEEDBACK_ARM_MINIMUM_N`.
- **What is NOT resolved**: the §4.3 / §2 harness is still unbuilt, and is now the only path to an answer that does not wait on user volume. It stays open as the [2026-09-16] Compaction v2 revisit (2026-10-02) and as trigger 1 on both waivers. **Resolving these entries is a correction to the record, not a quality finding.**
- **Reviewed in**: reviews/2026-09-18.md ▸ Proposal #3

### [2026-09-04] Retire the POC-comment feedback mechanism from both kaizen skills; adopt two verification rules → RESOLVED — **SHIPPED**, (a) as a permanent decline with the replacement named
- **Decision**: resolved by outcome. Sixth cycle; the edits landed the only way a process item ever could — with Phil in the session, since the skill forbids unilateral skill-file edits.
- **Reasoning**: **(a) declined permanently and logged** (`decisions.md` [2026-09-21]) — seven cycles, 0 comments across #926/#1045/#1046, tiebreak never fired, while 6 of 9 proposals converted through merged PRs. Both SKILL.md files now open review-prep with a **scorecard of the prior review's proposals** and require reading **open PR branches** for `docs/kaizen/` entries before ranking — the channel that actually corrected the 2026-09-18 review, via PR #1147's own branch. `POC findings` → `Evidence` (measured / verified on disk / asserted); tiebreak → measured-over-asserted. The two scheduled-task prompts were updated to match. ⚠️ **(b) and (c) did NOT ship** — the quoted-command rule for internal-audit numbers and the "never resolve a flake on a green streak" rule are still only prose in this entry. Re-queued below.
- **Reviewed in**: reviews/2026-09-18.md ▸ Proposal #4

### [2026-09-18] Fix the kaizen pipeline spacing — this week's review ran without a research doc → RESOLVED — **SHIPPED**, both halves
- **Decision**: resolved by outcome. The review recommended "move review-prep to ~10am MT, **or** add the preflight"; both were done, because the gap is sized to a runtime that can grow.
- **Reasoning**: `kaizen-review-prep` moved `0 8 * * 5` → **`0 10 * * 5`**. Next fire 2026-09-25: research 12:12Z, prep 16:05Z — **~3h53m** against the 2h18m worst observed scan, where the old schedule would have given ~1h53m and repeated the failure. The preflight is now in the skill and in the scheduled-task prompt: an absent or still-running research doc must be **stated in the review doc's header**, proceeding queue-first. Both skill descriptions now say ~4 hours instead of ~2.
- **Reviewed in**: reviews/2026-09-18.md ▸ Proposal #5

### [2026-05-15] Wire per-tool `duration_ms` into `tool_result` SSE → RESOLVED — **DECLINED**, superseded by `agent_status`
- **Decision**: declined and logged (`decisions.md` [2026-09-21]). Eleventh cycle, five decline recommendations, zero keystrokes.
- **Reasoning**: `agent_status` ships Strands' own measured `durationMs` on `tool_end`, on a channel that costs nothing against the prompt. The deliberate non-persistence of those durations is a recorded `CLAUDE.md` decision, so a duration on `tool_result` would re-open it by the back door. Re-open only with a concrete consumer needing timings **persisted and replayed** on `GET /messages`.
- **Reviewed in**: reviews/2026-09-18.md ▸ Carried Over

### [2026-05-10] Audit `oauth_required` SSE flow against ref-repo's mid-tool-call 401/403 handling → RESOLVED — **DECLINED as scoped**
- **Decision**: declined and logged (`decisions.md` [2026-09-21]). Eighth surfacing, ~17 weeks past its revisit date; reviews/2026-08-14 said it must not carry a fifth review and it carried three more.
- **Reasoning**: an open-ended audit against a reference repo, with no entry point and no failure ever named, is not a kaizen item. The flow was hardened four times in the interval by work that started from concrete symptoms instead — pre-flight `oauth_required`, vault warm-up before emit, the 424-destroys-409 fix, the MCP-App-call bypass. Name a symptom and it is ordinary bug work; the standing audit is closed.
- **Reviewed in**: reviews/2026-09-18.md ▸ Carried Over

### [2026-09-11] Fix the nightly, both halves — anchor the branding specs' paths, and put `--coverage` where PR CI can see it → RESOLVED — **BOTH HALVES SHIPPED**; seven consecutive nightly greens
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Last review's Proposal #1, and it converted. `Nightly Build & Test` on `main` has run **seven consecutive successes** (2026-09-11T17:50Z, 2026-09-11T20:50Z, then 09-12 → 09-18 daily) after seven consecutive failures (09-05 → 09-11). Both root causes are closed: the `--coverage` path-resolution class and the wedged `nightly-develop-PlatformStack` `DELETE_FAILED` stack. ⚠️ **The structural half is worth re-checking once**: the review's fix specified putting the coverage invocation *somewhere a PR can see*, because PR CI never passes `--coverage` and so structurally cannot catch that class again. Seven greens prove the specs pass; they do not prove a PR would now catch a regression in them. If `test-frontend` still runs `--coverage` only on the nightly, the gap the entry named is still open — re-queue that half alone. Per the [2026-09-04] rule (c), this is resolved on a **root-cause fix**, not on the green count.
- **Reviewed in**: reviews/2026-09-18.md ▸ What Shipped

### [2026-09-11] Correct the rate provenance in `CLAUDE.md` and make cache-read a per-model input — Grok 4.6 is the second ratio-breaker → RESOLVED — **SHIPPED**, all three parts verified on disk
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Last review's Proposal #2, converted **standalone** — no carrier, which is the observation that falsified reviews/2026-09-11.md ▸ Take. Verified 2026-09-18: **(1)** `CLAUDE.md` now reads *"per-model AWS **model cards** are authoritative for Claude, Nova and the OpenAI/Mantle family; the **Price List API** is authoritative for xAI, Google and AgentCore"*, with the 10-Claude-SKU / none-newer-than-Claude-3 enumeration recorded as the reason and the 1.100× Regional premium preserved as still reproducing. **(2)** Zero remaining `$2.50/MTok` or `$2.5/MTok` sites across `backend/src`, `infrastructure/lib` and `frontend/ai.client/src` (was six). **(3)** Cache-read is now a per-model **input**: `ratesWithDerivedCache(input, output, cacheReadMultiplier = DEFAULT_CACHE_READ_MULTIPLIER)` with the docstring *"Pass `cacheReadMultiplier` when a model's card says otherwise"* — the hardcoded `input × 0.1` is gone. **Residue carried, not dropped**: Grok 4.6 should still be treated as **non-cached** in projections (0.25× read, no cache-write SKU, implicit-only caching) until measured against `cacheStatus` on a real warm turn, and AWS was repricing the GPT-5.6 family in GovCloud — re-check us-west-2.
- **Reviewed in**: reviews/2026-09-18.md ▸ What Shipped

### [2026-09-11] Add GPT-6 Astra at the 272K tier — and make the context-tier boundary a catalog field → RESOLVED — **SHIPPED** at the 272K tier, with the caching caveat carried into the code
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Last review's Proposal #4, converted standalone. `CURATED_BEDROCK_RESPONSES_MODELS` now carries `key: 'gpt-6-astra'` / `modelId: 'us.openai.gpt-6-astra'` at `ratesWithDerivedCache(11.0, 55.0)` (Geo CRIS Short), `maxOutputTokens: 128_000`, `knowledgeCutoffDate: '2026-04-30'`, and a non-empty `supportedParams` via `openaiResponsesParams(128_000)` that omits temperature — per **#915**, never an empty `supportedParams`, which the guard reads as a bypass. `model-catalog.page.spec.ts` pins the id and the $11.00 input rate. **The entry's own ⚠️ made it into the source rather than being lost at merge**: an eleven-line comment records that Astra's card lists prompt caching under `bedrock-mantle` **only** while this row routes over `bedrock-runtime`, and explains why `supportsCaching` still inherits `true` (a `false` would zero the cache-rate fields and price cached tokens at $0.00 while AWS bills them in full — a stale capability chip is the cheaper error). **Residue carried**: that verification is still owed before anyone banks cache savings on this row. The **context-tier-boundary catalog field** — the generalization half of the entry — did **not** ship; `maxInputTokens` still doubles as capability bound and pricing cap, correct only because the cap is pinned at 272K. Re-queue that half if a second tiered model lands.
- **Reviewed in**: reviews/2026-09-18.md ▸ What Shipped


### [2026-09-11] ✅ VERIFIED NOT APPLICABLE — AgentCore SDK #659 (silent SSE corruption on unserialisable events) → RESOLVED — **premise verified NOT APPLICABLE**
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Closed on inspection in research/2026-09-11.md and recorded so it is not re-proposed. Verified three ways: we never import `BedrockAgentCoreApp` (zero grep hits — we run our own FastAPI app in the Runtime container and hand-roll SSE); `stream_processor.py:117-121` base64-encodes `bytes` explicitly; and `_create_event()` at `:157` runs `_serialize_object(data)` on every emitted event, with `redactedContent` routed through it at `:910`. The scanning subagent ranked this "highest of the week for us" and it is not a finding — the negative result is.
- **Reviewed in**: reviews/2026-09-11.md

### [2026-09-05] ✅ RESOLVED — PROD `gpt-5.4` cache rate set → RESOLVED — **DONE**, verified on the record
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Prod `openai.gpt-5.4` carries `supportsCaching: true`, `cacheReadPricePerMillionTokens: 0.275` and `cacheWritePricePerMillionTokens: 0` as of 2026-09-05T17:41Z. The entry was already self-marked resolved; moved here by `kaizen-review-prep` 2026-09-11. ⚠️ **History is not corrected** — pricing snapshots are captured per message at write time, so turns recorded before 17:41Z keep a $0.00 cache cost and an inflated savings credit; any prod gpt-5.4 cost figure quoted before that timestamp is wrong in both directions. **Residue carried, not dropped**: prod `google.gemma-4-31b` is also `caching=False` and deserves one warm-turn check — re-queue if it matters.
- **Reviewed in**: reviews/2026-09-11.md

### [2026-09-04] Finish the #914 rate correction — six stale sites, a per-model cache-read ratio, and a provenance claim that doesn't reproduce → RESOLVED — **MERGED** into the [2026-09-11] provenance entry; the ⚠️ is settled
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: The blocking ⚠️ on this entry — two consecutive scans disagreeing about whether the AWS Price List API carries Claude 4.x/5.x rates — is **settled, against the claim**. research/2026-09-11 re-ran the enumeration against the republished offer file (`20260804165549` → `20260911124408`, 10,998 → 11,657 SKUs) and reproduced last week exactly: **10 Claude SKUs, none newer than Claude 3**, and no us-west-2 SKU at all for Haiku 4.5 / Sonnet 4.6 / Fable 5.1 / GPT-5.4 / Nova Micro. Correct provenance: **per-model AWS model cards for Claude, Nova and the OpenAI/Mantle family; the Price List API for xAI, Google and AgentCore.** **The work itself is NOT done** — the six `$2.5/MTok` sites and the hardcoded `cacheRead = input × 0.1` helper are verified still on disk as of 2026-09-11, two reviews after first being listed. It continues in the [2026-09-11] "Correct the rate provenance in `CLAUDE.md`…" entry, which now also carries **Grok 4.6 as a second live ratio counterexample** (0.25× cache-read, and no cache-write SKU at all).
- **Reviewed in**: reviews/2026-09-11.md ▸ Proposal #2

### [2026-09-04] Gate the Strands 1.51 → 1.54 bump on the system-cachePoint collision → RESOLVED — **BUMP SHIPPED** (#1012); collision residue **MERGED** into the [2026-09-11] entry
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: `strands-agents` 1.51.0 → **1.55.0** shipped in [#1012](https://github.com/Boise-State-Development/agentcore-public-stack/pull/1012) (release 1.20.0, 2026-09-09), past the 1.54 this entry was written against. It was taken as the instrumented experiment this entry specified, not a routine bump: two arms against real Bedrock on the same salted prompt minutes apart — 1.51 wrote 7,059 cache tokens, **1.55 read the entry 1.51 wrote** — so Bedrock itself certified the cacheable prefix byte-identical across the version boundary. Check (a) is answered: 1.55 adds `_should_cache_system()` guarded on `not any("cachePoint" in block …)`, and `AgentFactory.create_agent` always places ours first on an equivalent predicate, so **no path doubles up**; upstream's docstring independently says a hand-placed system point is "honored rather than doubled". #1012 also caught a rename the upstream release notes omitted (Nova Sonic moved packages; `voice_agent.py` swallows the `ImportError`, so Voice Mode would have switched off fleet-wide behind one INFO line). **Residue carried, not dropped** — checks (b) and (d) are unfinished and live in the [2026-09-11] "Retire the hand-placed system `cachePoint`" entry: the comment at `agent_factory.py:267` still asserts the false 1.51-era invariant, and `bedrock_cache_points_supported()` may now be redundant since upstream #4168 closed 2026-09-04.
- **Reviewed in**: reviews/2026-09-11.md ▸ Proposals #3 and #10

### [2026-05-10] Scope AgentCore Runtime BYO filesystem (S3 Files / EFS) for persistent agent workspaces → RESOLVED — **SUPERSEDED** by the [2026-09-08] AgentCore Runtime workspaces entry
- **Decision**: resolved by outcome (a merged PR or a superseding entry), not by a review mark.
- **Reasoning**: Same feature, re-written Unlocks-led with the API verified against our pinned botocore rather than docs prose: `CreateAgentRuntime.filesystemConfigurations` takes `sessionStorage` / `s3FilesAccessPoint` / `efsAccessPoint` / `capacityProviderVolume`, with `lifecycleConfiguration` as the sibling knob. The [2026-09-08] entry carries every open question this one raised (multi-tenancy layout, RBAC mount paths, GA-vs-preview) plus two it did not: the **deletion-path governance blocker** — a persistent filesystem holding user files is invisible to our takedown/delete machinery, so if a user deletes a conversation, nothing deletes the workspace — and the **three-way `workspace` naming collision**. This entry was deferred 2026-05-15 until 2026-06-12 and carried three months past it; closing the duplicate rather than carrying both. ⚠️ `boto3`/`botocore` are pinned at 1.43.68 (24 releases behind), which gates the `filesystemConfigurations` shapes the successor depends on.
- **Reviewed in**: reviews/2026-09-11.md ▸ Carried Over

### [2026-08-28] Correct the cache-write premium and fix the Global/Regional rate tier → RESOLVED — **SHIPPED IN PART** (#914)
- **Source**: research/2026-08-28.md ▸ Top 5 #1 — AWS **Price List API** (us-west-2, `AmazonBedrockFoundationModels`), cross-checked against https://platform.claude.com/docs/en/build-with-claude/prompt-caching. Verified locally at `frontend/ai.client/src/app/admin/manage-models/models/curated-models.ts:135-141`.
- **Surface**: docs / frontend / backend (`CLAUDE.md` — the "$2.50/MTok cache-write premium" appears twice, in the prompt-cache contract and the cost-effectiveness tenet; `curated-models.ts` Claude templates' four rate fields; the managed-models DynamoDB rows in dev/prod; the read path at `apis/shared/costs/pricing_config.py:75`)
- **Effort × Impact**: L × H
- **Subtracts**: yes — a wrong constant that gates merges on the model call path, plus (optionally) a hand-maintained duplicate of AWS's own price list
- **Unlocks**: cost numbers that are actually right — the precondition for every other cost decision including the Strands-bump measurement below; plus a possible **~9% cut on all model spend** if `global.*` profiles are permissible (they price 9.1% below `us.*` CRIS across input, output, cache-read and cache-write, and we already run one)
- **Status**: open — **recommended #1, and the cheapest item in the scan.** Two verified facts: (1) Bedrock's cache-write premium is **not a flat $2.50/MTok — it is a 1.25× multiplier on base input** (2× at 1h TTL, read 0.1×), so the doc **understates Sonnet 4.5 cache-write by 65% and overstates Haiku 4.5 by 82%**; $2.50 matches only Sonnet 5's *Global* rate. (2) Our `us.anthropic.*` ids are **Regional CRIS**, priced exactly 10% above Global — but `curated-models.ts` declares `us.anthropic.claude-haiku-4-5-20251001-v1:0` (our default model) with the **Global** numbers ($1.00/$1.25/$0.10/$5.00 vs Regional $1.10/$1.375/$0.11/$5.50). Ratios right, base 10% low. ⚠️ **Do NOT retroactively rewrite historical cost rows** — fix forward and annotate, or the time series the cost-effectiveness arc depends on loses comparability. Also needs one query against the managed-models table in dev to see what admins actually seeded (the `3.75` figures in `calculator.py:43` / `pricing_config.py:59` are **docstring examples, not live defaults** — the live path reads the DynamoDB row).
- **Decision**: Resolved — shipped in part.
- **Reasoning**: PR [#914](https://github.com/Boise-State-Development/agentcore-public-stack/pull/914) (merged 2026-09-03) corrected the cache-write rule and the Global/Regional tier in `CLAUDE.md` and `curated-models.ts`. Verified 2026-09-04: the same `$2.5/MTok` constant survives in `model_config.py:380`, `turn_based_session_manager.py:19`, `test_compaction_stability.py:8`, `test_prompt_cache_observability.py:464` and `docs/specs/compaction-over-threshold-cache-spiral.md:13,252`; the replacement helper hardcodes `cacheRead = input * 0.1`; and `CLAUDE.md:42`'s Price List API provenance claim did not reproduce on the 2026-09-04 scan. **The unfinished remainder is the [2026-09-04] entry of the same subject** — this entry is closed so the work is tracked in exactly one place.
- **Reviewed in**: reviews/2026-08-28.md ▸ Proposal #1 (Ship) → reviews/2026-09-04.md ▸ Proposal #1 (remainder)

### [2026-08-28] Take Strands 1.51 → 1.54 as an instrumented cache experiment, not a routine bump → RESOLVED — **MERGED** into the [2026-09-04] gate entry
- **Source**: research/2026-08-28.md ▸ Top 5 #2 — https://github.com/strands-agents/sdk-python/pull/3681 (**BREAKING**, 1.53.0) · https://github.com/strands-agents/sdk-python/pull/3858 (fixes the #3758 blocker) · https://github.com/strands-agents/sdk-python/pull/3999 (`cancel_signal`, 1.54.0) · https://github.com/strands-agents/sdk-python/pull/2326 (history-mutation byte-stability, 1.54.0)
- **Surface**: backend (`core/model_config.py:349-391` — the three-point comment block + `CacheConfig(strategy="auto")`; `core/agent_factory.py:199-213` — our hand-built system cachePoint; `tests/agents/main_agent/core/test_bedrock_cache_points.py` — the position test that is the safety net; `session/turn_based_session_manager.py` — the compaction baseline #3886 moves; `backend/pyproject.toml:59` and `:74`)
- **Effort × Impact**: M × H
- **Subtracts**: likely yes, in the best possible place — our hand-built `SystemContentBlock` cachePoint and the 40-line comment justifying it; also strikes the stale "blocked by #3758" caveat on the [2026-08-14] cookbook entry
- **Unlocks**: `cancel_signal` — the first primitive that can actually **stop an in-flight Bedrock call** when a client disconnects (our #863 fix releases the lease and keeps paying); usable per-section TTLs, which are the precondition for a per-lane TTL policy that two independent harnesses converged on this month
- **Status**: open — **the collision is the point.** `CacheConfig(strategy="auto")` now places a **system-prompt cache point automatically** (#3681), and we already hand-place one. The comment at `model_config.py:358` explicitly asserts auto "does not touch the system/tools points" — **no longer true on 1.53.0+**, and it will actively mislead the next person who bumps. Order of work: (a) **diff the 1.51→1.54 wheels, not the release notes** — they are monorepo-wide and #3505's `ContextManager` claim is TypeScript-only; (b) determine whether auto's system point duplicates or replaces ours and delete ours if equivalent; (c) confirm we're still inside Bedrock's 4-point budget via the position test; (d) measure `cacheStatus` / `toolConfigHash` / `systemPromptHash` / read-vs-write tokens on real `C#` rows before and after, treating `partial_miss` rate as the primary signal. Be willing to pin at 1.52.0 if 1.53's placement is worse than ours. ⚠️ Note our own issue #3348 (rolling message cachePoints) had **no movement** and #3681 makes its budget question *more* constrained — a bump-and-ping is no longer enough; offering the `message_cache_points` policy decision or a PR is the unblock.
- **Decision**: Resolved — merged, not declined.
- **Reasoning**: research/2026-09-04 sharpened this into `[2026-09-04] Gate the Strands 1.51 → 1.54 bump on the system-cachePoint collision` with verified specifics (four named checks; upstream #4168, filed 2026-09-04, confirms the `bedrock_cache_points_supported()` gate is load-bearing rather than redundant) and said in terms *"merge them at review"*. Two entries for one bump is how a premise drifts. The **comment fix was split out** as its own Low-effort item (reviews/2026-09-04.md ▸ Proposal #3) so the trap can be disarmed without waiting on the experiment. Still pinned `1.51.0`.
- **Reviewed in**: reviews/2026-08-28.md ▸ Proposal #6 (Ship, unactioned) → reviews/2026-09-04.md ▸ Proposals #3 + #7 (Defer 2 weeks → 2026-09-18)

### [2026-08-28] Make `supported_params` omission mean *unsupported*, and audit model lifecycle → RESOLVED — **SHIPPED** (#915)
- **Source**: research/2026-08-28.md ▸ Top 5 #3 — https://platform.claude.com/docs/en/about-claude/model-deprecations (`temperature`/`top_p`/`top_k` "Returns a 400 error when set to a non-default value" on Opus 4.7+; retirement floors Sept 29 / Oct 15)
- **Surface**: backend / frontend (`apis/inference_api/chat/routes.py:294-360` — the merge/filter and its pass-through loop; `agents/main_agent/core/model_config.py:45-102` — `_BEDROCK_PARAM_MAP` / `KNOWN_CANONICAL_PARAMS`; `curated-models.ts` Opus 4.7 + Sonnet 5 templates; `apis/shared/models/models.py` `SupportedParams`)
- **Effort × Impact**: L × H
- **Subtracts**: yes — one default inversion closes the entire class, instead of adding `temperature: {supported: false}` to every 4.7+ template and hoping nobody forgets one on the next model
- **Unlocks**: safe Opus 5 onboarding (it inherits the same restriction); the first model-lifecycle signal the registry has ever had
- **Status**: open — **verified end-to-end in code this run.** The chain: `temperature` ∈ `_BEDROCK_PARAM_MAP` → ∈ `KNOWN_CANONICAL_PARAMS` → the Opus 4.7 curated template **omits** it from `supportedParams` → so it is not in `seen_keys` → the pass-through loop forwards it ("Request keys for params the managed model says nothing about pass through untouched") → Bedrock → **hard 400, mid-stream.** Zero grep hits for any temperature-suppression guard in `backend/src/` or `frontend/ai.client/src/`. The trap is semantic: the curated templates express "not supported" by **omission**, and the filter reads omission as **permission**. Two pieces: (1) for a model that declares a spec at all, omission should mean unsupported — keep today's permissive behavior only for records with **no** spec, and log every omission-drop so the change is observable; (2) check `claude-haiku-4-5-20251001` (**42 refs**) and `claude-sonnet-4-5-20250929` (**18 refs**) against **Bedrock's** retirement schedule, not Anthropic's — the docs are explicit that partner platforms set their own dates.
- **Decision**: Resolved — shipped.
- **Reasoning**: PR [#915](https://github.com/Boise-State-Development/agentcore-public-stack/pull/915) `fix(models): treat an omitted supported_param as unsupported, not pass-through` (merged 2026-09-03). Closes the verified live 400 on Claude Opus 4.7+ / Sonnet 5 by inverting one default rather than adding a per-model check, ahead of Opus 5 entering the catalog. The **model-lifecycle audit half** (Bedrock-side retirement dates for `claude-haiku-4-5-20251001` and `claude-sonnet-4-5-20250929`) was not part of #915 — re-raise it if the Sept 29 / Oct 15 Anthropic floors start to matter; Bedrock sets its own schedule.
- **Reviewed in**: reviews/2026-08-28.md ▸ Proposal #2 (Ship)

### [2026-08-28] Retire the tool-mutation premise and strike two resolved MCP blockers → RESOLVED — **EXECUTED**
- **Source**: research/2026-08-28.md ▸ Top 5 #4 — https://platform.claude.com/docs/en/build-with-claude/prompt-caching (invalidation table: modifying tool definitions invalidates the entire cache; no beta header, parameter, or dated availability anywhere on the page) · https://raw.githubusercontent.com/modelcontextprotocol/ext-apps/main/specification/2026-01-26/apps.mdx (both verification questions answered) · https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning (back-compat explicitly specified)
- **Surface**: docs / process (`docs/kaizen/review-queue.md` only — no code)
- **Effort × Impact**: L × M–H
- **Subtracts**: yes — one entry retired outright, two verification blockers struck, three dependent framings freed
- **Status**: open — **three evidence-backed resolutions, and review-prep runs against this file in ~2 hours.** (1) **[2026-08-14] "Probe the mid-conversation tool-mutation beta"** → resolve as **premise not substantiated**; Anthropic's caching docs say the opposite and name no beta. It was last week's recommended #1, and its Unlocks section is cited as the unblocker for cross-source tool search, per-tool MCP enablement, and `@`-mention prefix cost — **restore those three to their own merits.** (2) **[2026-08-14] MCP Apps host migration** → **strike both "cheap verifications required before any code" prerequisites**: the capability id is confirmed **`io.modelcontextprotocol/ui` under `capabilities.extensions`** and `ui/notifications/tool-input-partial` is confirmed **present** in the spec — *both matching what `mcp_apps.py` already ships*. **Down-rank** the entry too, since back-compat for initialization-based revisions is explicitly specified. Also record that the [2026-05-29] entry resolved as "asserts an unverified identifier" **was right all along**. (3) **[2026-08-14] cost_optimization cookbook audit** → **strike the "⚠️ blocked by Strands #3758" caveat**; the Python-side fix shipped in 1.53.0 via #3858, so the layered-TTL technique (54% cheaper upstream) becomes available on the bump above. *(This skill does not edit `## Resolved` — that move is review-prep's job; this entry supplies the evidence.)*
- **Decision**: Resolved — executed.
- **Reasoning**: all three resolutions were carried out in reviews/2026-08-28.md ▸ Retirement Candidates and are recorded in the Resolved trail below: the tool-mutation probe retired as *premise not substantiated*, both MCP Apps verification blockers struck, and the stale `#3758` caveat struck from the cookbook entry. Nothing further to do — the entry was a docs/process action with no code surface.
- **Reviewed in**: reviews/2026-08-28.md ▸ Proposal #4 / Retirement Candidates

### [2026-08-14] Migrate the MCP Apps host off `initialize`/`serverInfo` to `server/discover` → RESOLVED — **MERGED** into the [2026-09-04] entry
- **Source**: research/2026-08-14.md ▸ Top 5 #2 — MCP **2026-07-28 is now the Current protocol version**; SEP-2575 removed the `initialize`/`initialized` handshake + `Mcp-Session-Id` — https://modelcontextprotocol.io/specification/versioning · https://blog.modelcontextprotocol.io/posts/2026-07-28/
- **Surface**: backend (`agents/main_agent/integrations/mcp_apps.py:673` — the `getattr(result, "serverInfo", None)` capture; `_mcp_apps_server_info` consumers ~L454–461 / L628–635; `streaming/stream_coordinator.py:1680` `ui_resource` header emission; the `ClientCapabilities(experimental=...)` subclassing at `mcp_apps.py:26`)
- **Effort × Impact**: M × M–H
- **Subtracts**: yes — retires the `initialize`-response dependency, and collapses the "fresh MCP session per call" concern behind the MCP Apps proxy-call 504 work (there is no protocol-level session left to preserve)
- **Unlocks**: conformance with a published host matrix (Claude, VS Code Copilot, M365 Copilot, Goose, Postman); readiness for **MRTR (SEP-2322)** — the sanctioned interrupt/resume shape, which would let OAuth consent and tool approvals resume *without* holding an SSE stream open against the 600s timeout; readiness for SEP-2243 header-based Gateway routing
- **Status**: open — **DOWN-RANKED 2026-08-28; both verification blockers STRUCK.** Supersedes the [2026-07-24] "prep the MCP Apps host for the 2026-07-28 spec" item. research/2026-08-28 answered both prerequisites against the apps spec source, and **both came back matching code we already ship**: the capability id is `io.modelcontextprotocol/ui` under `capabilities.extensions`, and `ui/notifications/tool-input-partial` is **present** in the spec (so the `ui_tool_input_partial` relay is safe). The "do not write code until verified" gate is therefore gone — but so is the urgency: MCP **explicitly specifies back-compat for initialization-based revisions**, so a server that upgrades keeps serving handshake-era clients. This is real work, not urgent work. Keep the handshake path as a compatibility branch (`server/discover` is mandatory for servers, **optional for clients**). Note for the trail: the [2026-05-29] entry resolved as "asserts an unverified identifier" **was right all along** — the identifier is confirmed, and confirming it was the cheap thing to do.
- **Decision**: Resolved — merged, not declined.
- **Reasoning**: superseded by the [2026-09-04] entry of the same name, which carries the same surface plus the fact that changed the urgency: **FastMCP 4.0.0 (2026-08-31, breaking)** shipped the sessionless protocol our Lambda-backed MCP servers actually run on, and Strands 1.53 is concurrently churning the `ClientSession` we monkeypatch. research/2026-09-04 said *"merge them at review"*. The MRTR-readiness half of the [2026-05-10] `oauth_required` entry folds in here as well.
- **Reviewed in**: reviews/2026-08-28.md ▸ down-ranked, both blockers struck → reviews/2026-09-04.md ▸ Proposal #9 (Defer 2 weeks → 2026-09-18; afternoon spike now)

### [2026-07-10] Wire a CloudWatch `ActiveSessionCount` alarm on the inference-api runtime → RESOLVED — **UNBLOCKED + MERGED** into the [2026-09-04] entry
- **Source**: research/2026-07-10.md ▸ Top 5 #5 — **NEW** AgentCore Runtime `ActiveSessionCount` metric (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/release-notes.html)
- **Surface**: infrastructure (CloudWatch alarm on the inference-api runtime's `AWS/Bedrock-AgentCore` `ActiveSessionCount` gauge; PlatformStack observability)
- **Effort × Impact**: L × M
- **Subtracts**: no — ops addition; justified as cheap early-warning for the exact failure class the agentcore bump fixes (defense-in-depth while the bump is pending)
- **Unlocks**: proactive detection of session-leak/exhaustion and the #482 hang (a hung container manifests as session pileup) before a 429
- **Status**: open — low-effort ops win that pairs with the agentcore bump. Alarm when concurrent sessions approach the raised quota (5,000 us-west-2).
- **Decision**: Resolved — merged, not declined. **The blocker cleared.**
- **Reasoning**: this entry sat open since 2026-07-10 because the metric did not exist. `AWS/Bedrock-AgentCore` now publishes `ActiveSessionCount` once per minute for Runtime and built-in tools, and PR #910 shipped the `AlarmFactory` that routes any alarm to `{prefix}-alarms` as a consequence of being used — so the work is now a ten-line construct change into one-week-old machinery. Tracked in the [2026-09-04] `ActiveSessionCount` + instance-based-Runtime entry, which research said to merge at review.
- **Reviewed in**: reviews/2026-09-04.md ▸ Proposal #6 (Ship part 1)

### [2026-08-14] Probe Anthropic's mid-conversation tool-mutation beta on Bedrock → RESOLVED — **premise not substantiated**
- **Source**: research/2026-08-14.md ▸ Top 5 #1; recommended **#1 (Ship)** in reviews/2026-08-14.md ▸ Proposal #1.
- **Decision**: **Retire.** Not declined-on-priority — the premise is contradicted by the primary source.
- **Reasoning**: research/2026-08-28 read Anthropic's caching documentation directly (https://platform.claude.com/docs/en/build-with-claude/prompt-caching). The invalidation table states flatly that **modifying tool definitions invalidates the entire cache**, and there is **no beta header, no parameter, and no dated availability** anywhere on the page. The entry rested on a single sentence in an Opus 5 announcement that the documentation does not support. It was last week's top recommendation and it was never actioned — so the cost of the wrong premise was one ranking slot, not a week of probing.
- **Residue carried forward**: the entry's `Unlocks` section was cited as the unblocker for **three** dependent framings — cross-source tool search, per-tool MCP enablement, and `@`-mention prefix cost. Those are **restored to standing on their own merits** and must no longer be described as blocked on a beta. None of the three is a queue entry in its own right today; they live in `project_tool_search_token_bloat_strategy`, `project_per_tool_mcp_enablement`, and `project_agent_mention_prompt_cache`. If any is re-proposed, it competes on its own cost/benefit against the real constraint, which is unchanged.
- **Reviewed-in**: reviews/2026-08-28.md ▸ Retirement Candidates + Week in Review.

### [2026-08-14] The two MCP Apps verification prerequisites + the [2026-08-14] cookbook `#3758` caveat → RESOLVED — **struck, entries kept**
- **Source**: research/2026-08-28.md ▸ Top 5 #4 · Retirement candidates.
- **Decision**: **Strike the blockers, keep the work.** Neither parent entry is retired; both had a gate on them that no longer applies.
- **Reasoning**: (1) The MCP Apps host-migration entry carried "two cheap verifications required before any code." Both were run against the apps **spec source** and both returned **in favor of code we already ship** — capability id `io.modelcontextprotocol/ui` under `capabilities.extensions`, and `ui/notifications/tool-input-partial` present. The gate is struck and the entry **down-ranked**, because MCP explicitly specifies back-compat for initialization-based revisions, so the degradation path is slower than the original entry assumed. It is real work; it is not urgent work. (2) The `cost_optimization` cookbook entry carried "⚠️ blocked by Strands #3758" on its layered-TTL technique. The Python-side fix shipped in **1.53.0 via #3858**, so the caveat is stale — the technique becomes available on the [2026-08-28] Strands 1.51 → 1.54 bump, and should be sequenced behind it since #3681 moves the placement it would tune.
- **Note for the trail**: the [2026-05-29] entry that was resolved on 2026-08-14 as "asserts an unverified identifier" **was correct** — the identifier is now confirmed. Resolving it on the grounds that the premise was unverified was the right call even though the premise turned out true; the cost of confirming was one fetch.
- **Reviewed-in**: reviews/2026-08-28.md ▸ Retirement Candidates.

### [2026-08-14] Resolve the stale review queue before `kaizen-review-prep` consumes it → RESOLVED — done, in two passes
- **Decision**: Resolved. Executed in **two** passes on the same day: (1) commit `a49d2656` on the research PR, at Phil's request, resolved **nine** entries — four `bedrock-agentcore` bumps, two Strands bumps, two nightly-CI entries, two MCP Apps spec-prep entries — and carried the real residue forward (#564; the un-adopted Strands capabilities); (2) this review pass resolved the **three** it left: this entry itself, plus the two duplicate caching-audit entries below.
- **Reasoning**: research/2026-08-14 wrote this as an explicit instruction to review-prep because `kaizen-research` does not normally edit `## Resolved`. Phil pulled the work forward into the research PR instead, which is strictly better — the ranking run then consumed a clean queue rather than one with four false premises. The entry's own status line said ✅ DONE while sitting in `## Open`, which is exactly the stub shape that gets re-ranked as live work next cycle.
- **Reviewed-in**: reviews/2026-08-14.md ▸ Week in Review + Retirement Candidates.

### [2026-07-17] Audit multi-provider prompt caching + [2026-07-10] audit whether caching engages in `to_bedrock_config` → RESOLVED — consolidated
- **Decision**: Superseded — both consolidated into the open **[2026-07-24] "Multi-provider prompt-caching audit"** entry, which carries the same surface (`to_bedrock_config` cache-point injection plus the Mantle/OpenAI legs) and adds the GPT-5.6 explicit-breakpoint motivation on top.
- **Reasoning**: Three dated entries described **one** audit against **one** surface, differing only in accumulated motivation — the same duplication pattern as the bump entries, just less loud. Issue [#642](https://github.com/Boise-State-Development/agentcore-public-stack/issues/642) stays **open** as the work-tracking issue. Two standing constraints survive the merge and must not be lost with the stubs: do **not** switch to `CacheConfig(strategy="auto")` expecting system-prompt caching (Strands #3144), and per reviews/2026-08-14.md ▸ Risks, per-section cache TTLs are now a hard `ValidationException` landmine (Strands #3758).
- **Reviewed-in**: reviews/2026-08-14.md ▸ Proposal #2 + Retirement Candidates.

### [2026-07-24] + [2026-07-17] + [2026-07-10] + [2026-07-03] Bump `bedrock-agentcore` off 1.9.1 (→1.17.0 / →1.18.0 / →1.18.1) → RESOLVED — SHIPPED
- **Source**: research/2026-07-24.md · research/2026-07-17.md · research/2026-07-10.md · research/2026-07-03.md ▸ each Top 5 #1
- **Decision**: Ship — **done**, no further action.
- **Reasoning**: PR #857 bumped `bedrock-agentcore` **1.9.1 → 1.21.0** (with `strands-agents` 1.48→1.51, `strands-agents-tools` 0.5.2→0.8.6, `aws-opentelemetry-distro` 0.17→0.19, `boto3` 1.43.9→1.43.68 across 4 files), released in 1.14.1 on 2026-08-13. Verified 2026-08-14: latest upstream is 1.21.0 — **zero version lag**. #482 (SSE deadlock, PR #563) and #571 (cross-process Memory event reorder, PR #572) are both **closed upstream**. All four entries chained through the same subject and repeated the now-false claim *"we're on 1.9.1, exposed today"*.
- **Residue carried forward**: **#564 is still open** — see the [2026-08-14] guard item under `## Open`.
- **Reviewed in**: resolved directly at Phil's request 2026-08-14 (ahead of reviews/2026-08-14.md); evidence in research/2026-08-14.md ▸ Version-pin lag + Retirement candidates.

### [2026-07-10] + [2026-07-03] Bump Strands (1.40 → 1.45 / → 1.47) → RESOLVED — SHIPPED, capabilities split out
- **Source**: research/2026-07-10.md ▸ Top 5 #2 · research/2026-07-03.md ▸ Top 5 #2
- **Decision**: Ship — **bump done**; un-adopted capabilities re-queued as their own entry.
- **Reasoning**: the pin is now **1.51.0** (#857), well past both entries' targets; latest upstream is 1.52.0, so lag is 1 minor / 5 days. The [2026-07-10] entry's own status line already read "the bump itself SHIPPED". The genuinely unfinished half — `continue_on_error`, optional hook ordering (#2559), `cache_tools_ttl`, `context_manager="auto"` — is now the **[2026-08-14] "Adopt the Strands capabilities the 1.51 bump made available but did not wire"** entry under `## Open`. `Limits` remains separately queued at [2026-07-17].
- **Reviewed in**: resolved directly at Phil's request 2026-08-14; evidence in research/2026-08-14.md ▸ Version-pin lag.

### [2026-07-24] Fix the nightly `DELETE_FAILED` stuck ephemeral stack + [2026-06-19] Nightly `exit 127` → RESOLVED — GREEN
- **Source**: research/2026-07-24.md ▸ Top 5 #5 · research/2026-06-19.md ▸ Top 5 #2
- **Decision**: Ship — **resolved by events**, no action needed.
- **Reasoning**: Nightly Build & Test has been **green 12 consecutive runs, Aug 3 → Aug 14**, and there have been **zero CI failures of any workflow in the last 12 days**. Both entries' premises — a wedged `DELETE_FAILED` ephemeral stack, and a ~14-failure `exit 127` install cluster — no longer reproduce. The dep-bump safety gate these entries existed to restore is functioning, and it vouched for #857.
- **Note**: neither entry records *which* fix closed it, so this is "resolved by observation" rather than "resolved by an identified commit". If Nightly regresses, re-open with a fresh diagnosis rather than reviving these.
- **Reviewed in**: resolved directly at Phil's request 2026-08-14; evidence in research/2026-08-14.md ▸ Internal Audit ▸ Activity.

### [2026-07-24] Prep the MCP Apps host for the 2026-07-28 spec + [2026-05-29] Align MCP Apps capability advertisement → RESOLVED — superseded (spec is now final)
- **Source**: research/2026-07-24.md ▸ Top 5 #4 · research/2026-05-29.md ▸ Top 5 #3
- **Decision**: Defer into the successor entry — superseded, **not** declined; the work is still wanted.
- **Reasoning**: both were written against a *moving RC* ("spec-final in 4 days", "before the RC stabilizes"). MCP **2026-07-28 is now the Current protocol version**, so the successor can be written against settled facts: the `initialize` handshake is gone, `server/discover` is the replacement (mandatory for servers, **optional for clients**), and MRTR/SEP-2322 + SEP-2243 are concrete follow-ons. ⚠️ Critically, the [2026-05-29] entry asserted `io.modelcontextprotocol/ui` is "spec-canonical" — the 2026-08-14 scan **could not confirm that identifier** against the spec source and saw a changelog reference to preserving `experimental` settings. Leaving it open would have propagated an unverified premise into an implementation.
- **Superseded by**: **[2026-08-14] "Migrate the MCP Apps host off `initialize`/`serverInfo` to `server/discover`"** under `## Open`, which carries the capability-identifier verification as an explicit precondition.
- **Reviewed in**: resolved directly at Phil's request 2026-08-14; evidence in research/2026-08-14.md ▸ MCP ecosystem ▸ Spec status.

### [2026-06-19] Bump Strands 1.40 → 1.44 + [2026-06-12] 1.43 + [2026-06-05] 1.42 + [2026-06-05] #2635 guard → RESOLVED — superseded by the [2026-07-03] 1.45 keystone
- **Decision**: Superseded — all four consolidated into the open [2026-07-03] "Strands 1.40 → 1.45 + hook ordering" item. The #2635 count-tokens guard folds into the bump.
- **Reviewed-in**: reviews/2026-07-03.md ▸ Proposal #2.

### [2026-06-19] Bump `bedrock-agentcore` 1.9.1 → 1.15.0 + [2026-06-12] 1.14.1 + [2026-05-22] 1.11.0 (×2) + [2026-05-22] #482 hand-written guard → RESOLVED — superseded by the [2026-07-03] 1.17.0 bump
- **Decision**: Superseded — all consolidated into the [2026-07-03] "bedrock-agentcore 1.9.1 → 1.17.0" item. Per research/2026-07-03.md the #482 fix is now **upstream in 1.17.0** (PR #563), so the queued hand-written guard converts to "bump the pin" — a library-native subtraction.
- **Reviewed-in**: reviews/2026-07-03.md ▸ Proposal #1.
- **Trail update 2026-08-14**: the [2026-07-03] item this pointed at is itself now resolved — the whole chain **shipped** in #857 (1.9.1 → 1.21.0). See the [2026-07-24]+[2026-07-17]+[2026-07-10]+[2026-07-03] consolidated resolution at the top of this section.

### [2026-06-12] Add Claude Fable 5 to model settings (+ the [2026-06-19] WITHDRAW) → RESOLVED — un-withdrawn, folded into the [2026-07-03] model-settings refresh
- **Decision**: Superseded — **NOT declined.** Fable 5 was revoked on Bedrock mid-June (forcing the withdrawal) and **reinstated Jul 1**. The reinstatement + Sonnet 5 GA are consolidated into the open [2026-07-03] "Model-settings refresh: reinstate Fable 5 + add Sonnet 5" item (US inference profile only; Global unstable).
- **Reviewed-in**: reviews/2026-07-03.md ▸ Proposal #3.

### [2026-06-12] Investigate + triage Nightly Build & Test (7 failures) → RESOLVED — consolidated
- **Decision**: Superseded — consolidated into the open [2026-06-19] nightly item (still open; #518 was incomplete, see that item).
- **Reviewed-in**: reviews/2026-07-03.md ▸ Proposal #9.

### [2026-06-12] Bump `starlette` 1.0.0 → 1.0.1 (CVE-2026-48710) → RESOLVED — shipped
- **Decision**: Resolved — `backend/pyproject.toml` now pins `starlette==1.3.1` (past the CVE floor) via PR #487 (June 18, "remediate 22 HIGH Dependabot findings"). Confirmed in research/2026-06-19.md's version-pin table.
- **Reviewed-in**: reviews/2026-07-03.md ▸ What Shipped.

### [2026-06-05] Make the context-breakdown badge interactive (Cursor) → RESOLVED — consolidated
- **Decision**: Superseded — consolidated into the open [2026-06-19] "interactive context-breakdown badge (Cursor + LibreChat convergence)" item.
- **Reviewed-in**: reviews/2026-07-03.md ▸ below-cap.

### [2026-05-22] Fast PR-gate for the deterministic test subset → RESOLVED — shipped (broader than proposed)
- **Decision**: Resolved — satisfied by **PR #490** (June 18, "ci: add pull_request test gate").
- **Reasoning**: #490 added `.github/workflows/ci.yml` on `pull_request → [develop, main]` with three parallel jobs — `test-backend` (`uv run pytest tests/`), `test-frontend` (vitest), `test-infra` (jest), SHA-pinned, `ubuntu-24.04`. This is **broader** than the proposed `supply_chain`+`architecture` subset: it runs the full backend pytest suite on PRs. **Premise change**: the "backend pytest isn't in CI" line (still repeated in research/2026-07-03.md) is now stale — backend pytest *is* a PR gate as of #490.
- **Reviewed-in**: reviews/2026-07-03.md ▸ Friction + What Shipped.

### [2026-05-29] Adopt Strands `Limits` for per-invocation cost/turn caps → RESOLVED — superseded (folded into the 2026-06-05 Strands 1.42 keystone)
- **Decision**: Superseded — consolidated into the [2026-06-05] "Strands 1.40 → 1.42 keystone bump" Open item.
- **Reasoning**: This item was gated on Strands 1.42, which released June 1. The 2026-06-05 research declared the consolidation: the keystone bump adopts `Limits` (cost cap) and `cache_tools_ttl` (#269) together. Tracking it as a separate item duplicates the keystone. The CloudWatch Bedrock-spend alarm half is carried in the keystone's surface area.
- **Reviewed-in**: reviews/2026-06-05.md ▸ Proposal #1 + Retirement Candidates (queue consolidation).

### [2026-05-22] Strands 1.40 → 1.41 bump + enable Bedrock prompt caching (#269) → RESOLVED — superseded (folded into the 2026-06-05 Strands 1.42 keystone)
- **Decision**: Superseded — consolidated into the [2026-06-05] "Strands 1.40 → 1.42 keystone bump" Open item.
- **Reasoning**: `cache_tools_ttl` (the #269 unblock this item targeted at 1.41) now ships in 1.42 alongside `Limits`. A single 1.40 → 1.42 bump covers both; the `starlette` 1.x transitive-conflict audit this item owed is folded into the keystone's blast-radius audit (`strands-agents-tools` 0.5→0.8 + `starlette` 1.2.1). #269 stays open as the work-tracking issue.
- **Reviewed-in**: reviews/2026-06-05.md ▸ Proposal #1 + Retirement Candidates (queue consolidation).

### [2026-05-22] Runaway-session cost guardrail — `max_turns` + CloudWatch Bedrock-spend alarm → RESOLVED — superseded (folded into the 2026-06-05 Strands 1.42 keystone)
- **Decision**: Superseded — consolidated into the [2026-06-05] "Strands 1.40 → 1.42 keystone bump" Open item.
- **Reasoning**: Strands `Limits` (1.42) is the library-native replacement for the hand-rolled `max_turns` guardrail this item proposed; the keystone adopts it and retires the hand-rolled equivalent. The CloudWatch Bedrock-spend alarm half is carried in the keystone's infrastructure surface area (the half the SDK can't provide).
- **Reviewed-in**: reviews/2026-06-05.md ▸ Proposal #1 + Retirement Candidates (queue consolidation).

### [2026-05-22] Pin `backup-data.yml` runner + actions to restore the CI gate → RESOLVED — pinned, CI green
- **Decision**: Resolved (not a logged kaizen decision — landed incidentally via the beta.27 release merge #365, May 21).
- **Reasoning**: `.github/workflows/backup-data.yml` is now correctly pinned — `runs-on: ubuntu-24.04`, `actions/checkout@de0fac2…# v6.0.2`, `astral-sh/setup-uv@d0cc045…# v6.8.0`. Deploy App API / Deploy Inference API failures stopped after May 20; Nightly Build & Test is green (May 24, 25, 28, 29; one isolated May 27 failure). The supply-chain pinning gate is restored. Flagged in reviews/2026-05-29.md ▸ What Shipped: the fix came through the release branch, not a deliberate kaizen action.
- **Reviewed-in**: reviews/2026-05-22.md ▸ Proposal #1 (verified resolved in reviews/2026-05-29.md)

### [2026-05-10] MCP Apps host renderer — multi-PR build (PRs #1–#7) → RESOLVED — shipped, host enabled
- **Decision**: Ship — build-out of the multi-PR initiative scoped in reviews/2026-05-10.md ▸ Proposal #1
- **Reasoning**: Build sequence complete and merged to `develop` 2026-05-18 → 2026-05-20 (PR #0, the renderer registry #339, is resolved separately below). PRs: #342 (PR #1/#2 — advertise MCP Apps UI extension on `initialize` + filter app-only tools), #343 (infra — sandbox-proxy origin CDK stack), #344 (PR #3 — emit `ui_resource` SSE via `resources/read` fetch path), #345 (`sandboxOrigin` field + `_meta.ui.permissions` object-shape fix), #346 (PR #4 — `<mcp-app-frame>` + postMessage bridge), #347 (PR #5 — app-initiated `tools/call` proxying + event broker), #348 (PR #6 — `ui/message`, `ui/update-model-context`, frontend consent + reload persistence), #349 (PR #7 — dogfood + flip `AGENTCORE_MCP_APPS_HOST_ENABLED` on, conditional CDK sandbox-origin SSM→env wiring). A 2026-05-19 → 05-20 dogfood pass surfaced host-renderer bugs absent from the scoping doc — fixed in a follow-up cluster: #352 (blob iframe + NG0910 dynamic-`allow` + Angular 21 fixes), #355 (dynamic per-resource CSP for the sandbox proxy), #356/#357 (shorten CFN/RHP Comment to the 128-char AWS cap), #358 (decode URL-encoded `?csp=`), #359 (remove `x-csp-debug` diagnostic), #360 (inner App iframe `allow-same-origin` to match the basic-host reference). Initiative behaviorally live; host enabled by default.
- **Reviewed-in**: reviews/2026-05-10.md ▸ Proposal #1 (scope only); build per `docs/kaizen/scoping/mcp-apps-host-renderer.md`

### [2026-05-15] Strands 1.39 → 1.40 bump (token-count audit + compaction double-fire check) → RESOLVED — shipped
- **Decision**: Ship — reviews/2026-05-15.md ▸ Proposal #6
- **Reasoning**: Shipped in PR #340 (`chore(deps): bump strands-agents 1.39.0 → 1.40.0`, merged 2026-05-18). Audit outcome: **accept the new `use_native_token_count=False` default** — the flag gates only `BedrockModel.count_tokens()`, which nothing in our cost / context-% paths reads (those read native Bedrock Converse `usage`); pinning `True` would add a redundant CountTokens API call per invocation. Compaction double-fire **confirmed absent** — Strands proactive compression is opt-in (`proactive_compression=None` default), operates on `ConversationManager` not our `TurnBasedSessionManager`; the `compaction` SSE event still emits exactly once (PR #243 invariant preserved; new regression test `test_compaction_sse_emit_once.py`). Full local backend suite: 2887 passed / 3 skipped on 1.40.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #6

### [2026-05-10] Promote tool-result rendering to a per-tool renderer registry (MCP Apps PR #0) → RESOLVED — shipped
- **Decision**: Ship — reviews/2026-05-15.md ▸ Proposal #5
- **Reasoning**: Shipped in PR #339 (`refactor(chat): tool-result renderer registry (MCP Apps PR #0)`, merged 2026-05-18). Pure refactor — implicit text/JSON/image switch lifted into a signal-backed `ToolRendererRegistryService` keyed by tool name; `DefaultToolResultComponent` reproduces prior markup verbatim (zero user-visible change); `calculator` / `fetch_url_content` / `create_visualization` migrated as proof points. 1014/1014 frontend tests green (14 new, DI-token overrides not `vi.mock`). Unblocks MCP Apps PR #1; the PR #4 MCP App renderer now plugs in as just-another-registered-renderer.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #5

### [2026-05-15] Bump `bedrock-agentcore` 1.6.4 → 1.9.1 → RESOLVED — shipped
- **Decision**: Ship — reviews/2026-05-15.md ▸ Proposal #1
- **Reasoning**: Shipped in PR #337 (`chore(deps): bump bedrock-agentcore 1.6.4 → 1.9.1 (+ coupled boto3 1.43.9)`, merged 2026-05-18). Closes the structural version-pin lag now that Dependabot version-updates are disabled (#293); first proof the kaizen loop catches lag without Dependabot.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #1

### [2026-05-15] Audit and fix `/ping` to emit `time_of_last_update` (#471) → RESOLVED — shipped
- **Decision**: Ship — reviews/2026-05-15.md ▸ Proposal #2
- **Reasoning**: Shipped in PR #338 (kaizen bundle, merged 2026-05-18). `/ping` now emits an integer `time_of_last_update` + corrected `Healthy` casing. Accepted trade-off documented in the PR: a fresh per-ping timestamp disables ping-based idle reaping for this runtime — we can't report `HealthyBusy` without async-task busy tracking (deferred `async_mode` work).
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #2

### [2026-05-15] Defensive A2A AgentCard `capabilities={"streaming": True}` check → RESOLVED — guard documented
- **Decision**: Ship (docs-only) — reviews/2026-05-15.md ▸ Proposal #4
- **Reasoning**: Resolved in PR #338 (merged 2026-05-18). A2A is client-only today (no server `AgentCard` exists), so there is no code site to patch. Added a forward-looking guard to `CLAUDE.md`: the first A2A server construct MUST advertise `capabilities` with `streaming=True`, else A2A clients hang ~40 min (ref-repo `50c9112`).
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #4

### [2026-05-10] Close issues #266 and #267 — features already in our Strands 1.39 pin → RESOLVED — decided (NOT closed; premise corrected)
- **Decision**: Decided, premise corrected — reviews/2026-05-15.md ▸ Proposal #7 (via PR #338)
- **Reasoning**: The review's "phantom tech debt — close them" framing was **wrong**. #266 (large tool-result offload) and #267 (context-window lookup fallback) are live, well-specified Strands adoption/wiring tasks whose 1.39 precondition is now met. Decision (PR #338, GitHub-only): posted "unblocked, keep open" comments on both — NOT closed. Logged in decisions.md so future research does not re-propose closing them.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #7

### [2026-05-10] Replace dead source URLs in `kaizen-research` skill (+ starter-toolkit slug) → RESOLVED — shipped
- **Decision**: Ship — reviews/2026-05-15.md ▸ Proposal #9
- **Reasoning**: Shipped in PR #338 (merged 2026-05-18). Replaced/dropped dead source URLs in `kaizen-research/SKILL.md`; fixed `aws/amazon-bedrock-agentcore-*` → `aws/bedrock-agentcore-*` slug — the review flagged the starter-toolkit; the sdk-python line had the same typo and was also fixed.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #9

### [2026-05-10] Add Reddit `.rss` or Reddit MCP to `kaizen-research` → RESOLVED — declined
- **Decision**: Decline — reviews/2026-05-15.md ▸ Retirement Candidates
- **Reasoning**: research/2026-05-15.md confirmed Reddit is blocked at the *domain* level via WebFetch (not just the HTML path), so the proposal as scoped is infeasible. Logged in decisions.md; revisit only if a Reddit MCP or `curl`-via-Bash-with-UA-header path becomes available.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Retirement Candidates

### [2026-05-10] Scope an MCP Apps host renderer in our chat (multi-PR initiative) → RESOLVED — scoping landed
- **Decision**: Ship (scope only) — reviews/2026-05-10.md ▸ Proposal #1
- **Reasoning**: Scoping doc `docs/kaizen/scoping/mcp-apps-host-renderer.md` landed in PR #296 (May 14, 2026). Four open architectural questions locked: sandbox-proxy origin, app-initiated `tools/call` plumbing, `ui/update-model-context` storage in Strands `agent.state`, full v1 method scope. PR #0 → PR #6 sequence defined; build work is now tracked via the renderer-registry queue item (PR #0 of that sequence).
- **Reviewed-in**: reviews/2026-05-10.md ▸ Proposal #1

### [2026-05-10] Triage Nightly Build & Test failure cluster (9× since May 6) → RESOLVED — fixed
- **Decision**: Ship — reviews/2026-05-10.md ▸ Proposal #6
- **Reasoning**: PR #290 (`Fix e2e testing in nightly`, May 12) landed. The Nightly Build & Test workflow has been silent since — research/2026-05-15.md confirms 0 failures in the May 10–15 window. Loop caught and resolved CI hygiene.
- **Reviewed-in**: reviews/2026-05-10.md ▸ Proposal #6

### [2026-05-10] Bump `bedrock-agentcore` 1.6.4 → 1.9.0 → RESOLVED — superseded
- **Decision**: Superseded
- **Reasoning**: Replaced by the 2026-05-15 re-prioritized entry (`1.6.4 → 1.9.1`) — lag widened from 3 → 4 versions in window, and Dependabot version-updates were disabled by #293 (May 13), so the lag is now structural rather than incidental. The re-prioritized entry shipped in PR #337.
- **Reviewed-in**: reviews/2026-05-15.md ▸ Proposal #1
