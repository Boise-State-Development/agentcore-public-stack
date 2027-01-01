# Cross-source tool-search strategy for MCP token bloat

Status: analysis (2026-07-04), plus a proposed [design](#design-find-then-call-personal-assistants-first) for personal assistants (2026-12-23). Nothing is built.
Last updated: 2026-12-23

## Problem

Tool schemas for all four tool sources — built-in (code-interpreter/browser),
external MCP via Lambda (`mcp_external`), Gateway MCP targets, and A2A — are
serialized into the Bedrock `toolConfig` on **every turn**. As the catalog
grows this becomes a large, constant input-token cost (measured as the
`toolTokens` partition by `ContextAttributionHook`). There is no lazy/deferred
tool exposure today.

## The convergence seam

All four sources converge only at
[`BaseAgent._build_filtered_tools()`](../../backend/src/agents/main_agent/base_agent.py) →
flat list → Strands → serialized into Bedrock `toolConfig` every turn.

Any cross-source search MUST live at this seam — it is the only layer that sees
all four sources.

## What each mechanism can cover

- **Gateway semantic search** — the built-in `x_amz_bedrock_agentcore_search`
  tool, enabled at gateway create with `listingMode=DEFAULT`. Embeds each
  registered target's tool metadata into a serverless vector store; the agent
  calls it via MCP `tools/call` and gets the top ~10–15. **Covers Gateway
  targets only** — not built-in, not `mcp_external`, not A2A. We don't consume
  it yet: `FilteredMCPClient.list_tools_sync` lists all gateway tools and ships
  all matching schemas, so gateway tools currently pay full token cost.
  Sub-lever: migrate `mcp_external` → Gateway targets (`protocol=mcp`) to widen
  vector-store coverage.

- **FastMCP tool-search transform** — server-side, searches only that one
  server's own tools. Not privy to our catalog. Legit only as an in-server
  tactic for a single bloated FastMCP server.

- **Anthropic native Tool Search Tool** (`tool_search_tool_bm25_20251119` /
  `_regex_`) — **RULED OUT on our path.** It is a server-side tool; on Bedrock,
  server-side tools are available via `InvokeModel` only, not Converse. Strands
  drives Bedrock via `converse_stream`. (Note: `anthropic_beta` *flags* like
  fine-grained-tool-streaming DO pass through Converse `additionalRequestFields`;
  server-side *tools* do not — different mechanism.)

- **AWS Agent Registry (Preview)** — a managed discovery service exposed as a
  remote **MCP endpoint**. MCP servers, agents, skills, and custom resources are
  published as *records*, validated against protocol schemas, curated through an
  approval workflow, and searched via hybrid semantic+keyword. Auth is IAM or
  corporate JWT. See [Registry as a dynamic tool-discovery tier](#registry-as-a-dynamic-tool-discovery-tier).

## Recommended tiers

0. **Curate first** — assistant/role-scoped `enabled_tools` profiles. Search only
   pays off when ONE assistant needs a large universe but few tools per turn.
1. **Consume Gateway semantic search** for the gateway slice + migrate external
   onto the gateway (mostly AWS-managed, ~80–90% of the win).
2. **Unified `search_tools(query)` facade** at `_build_filtered_tools`,
   delegating the gateway slice to `x_amz_bedrock_agentcore_search` and indexing
   the residual off the DynamoDB catalog / S3 Vectors / Bedrock KB.

### Tier-2 gotchas

Strands fixes the tool list at agent construction (cache keyed on `tools_hash`
in `inference_api/chat/service.py`) → dynamic promotion needs an agent rebuild
or runtime tool registration (the real cost). Must **append** schemas (like
Anthropic native does), not rebuild — a naive rebuild invalidates the prompt
cache after the insertion point on every search and can cost more than the bloat
removed.

## Registry as a dynamic tool-discovery tier

AWS Agent Registry is a *discovery + governance* layer, not an execution layer —
it catalogs and advertises resources but does not run them. That makes it a
candidate **dynamic-discovery** answer to the token-bloat problem, distinct from
the tiers above:

- **How it would cut bloat.** Instead of front-loading every tool schema into
  `toolConfig`, the agent queries the Registry's MCP-native endpoint
  semantically for the right tool/sub-agent at the point of need, and we promote
  only the matched schemas at the seam. This is the same "discover then promote"
  shape as Tier-2, but the index + governance are AWS-managed rather than
  hand-rolled off DynamoDB/S3 Vectors.

- **Coverage vs. Gateway semantic search.** Gateway search covers Gateway
  targets only. Registry can catalog **any** resource type — MCP servers,
  agents, skills, custom records — so in principle it spans sources the Gateway
  vector store never sees (`mcp_external`, A2A leaf agents, Harness sub-agents).
  Registry advertises/governs; the Gateway still *connects* the tool for
  invocation. They are complementary, not overlapping.

- **Bonus: governance for free.** The approval workflow + curation is exactly the
  admin/RBAC posture in the admin-skills plan — an admin curates which tools and
  sub-agents are discoverable, rather than us building that workflow.

- **Still needs the seam.** Registry returns *records* (metadata + how to reach
  the resource), not live Strands tool objects. Discovery via Registry still
  terminates at `_build_filtered_tools` promotion + the Tier-2 append-not-rebuild
  constraint. Registry replaces the *index*, not the promotion machinery.

- **Caveats.** Preview / region-gated — not for a delivery-critical path yet.
  Registries are created via AgentCore control APIs, not CDK — a parallel
  provisioning surface to own (same posture as Harness and Gateway targets).

**Where it sits in the plan:** an alternative index backing Tier-2, and the
natural discovery/governance layer if we adopt Harness-as-leaf-sub-agents. Worth
a spike *after* the Tier-1 Gateway-search measurement, not before — Tier-1 is
lower-risk and mostly AWS-managed.

## Suggested next step (2026-07, superseded by the design below)

1-day Tier-1 spike — dev gateway `DEFAULT`/semantic, agent calls
`x_amz_bedrock_agentcore_search` instead of the full list, measure `toolTokens`
before/after.

## Design: find, then call (personal assistants first)

**Status:** proposed 2026-12-23, not built. It replaces the Tier-1 spike above as
the next step: Gateway search covers only Gateway targets, and most of an
assistant's connectors are `mcp_external`.

**In one paragraph.** A personal assistant sends the model a short, fixed tool
list: our own tools, a few connector tools the blueprint names, and two more,
`find_tools` and `call_tool`. Every other connector tool is registered on the
agent as today but left out of `toolConfig`. The model finds one with
`find_tools`, which returns its definition into the conversation, and runs it
with `call_tool`. A hook turns that call into the real one before any of our
approval, audit or concurrency code sees it.

### 1. Why the personal assistant

- **It is the case Tier 0 can't curate away:** one Agent, many connectors, a few
  used per run.
- **Its cache is usually cold.** A brief, or any run more than an hour after the
  last, writes the whole prefix again. Before the 1-hour TTL, the dev
  watcher's first-call writes (about 32k tokens) were 42% of its spend
  (`quiet-watcher.md` §6.2).
- **Haiku 5.5 bills 5x past 100,000 tokens**, on every bucket. `curated-models.ts`
  records that a ~90K connector `toolConfig` already puts turns over the line.
  Compaction can't help, because it can't cut a tool prefix.
- **Tool choice degrades** past 30–50 tools, by
  [Anthropic's documentation](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool).

What 55,000 tokens of definitions cost to write once at the 5-minute rate (55k is
Anthropic's example for five servers, and close to what prod shows below):

| Model | All loaded | With search, up to 4,000 tokens found |
|---|---|---|
| Haiku 5.5 ($0.11/MTok) | $0.0076 | $0.0006 |
| Sonnet 5.6 ($2.20/MTok) | $0.151 | $0.011 |

Search also adds one or two model rounds when a tool is first needed. Those
re-read the cached prefix and write a short call. **Below about 10k tokens of
connector definitions the saving is too small to be worth a lookup**, so such a
blueprint should keep loading everything.

**Sized on prod, 2026-11-23 to 12-23** (read-only, content-free). The catalog has 40
connectors, 36 of which list their tools: 411 in all. Of 6,074 conversations, 81%
had 0–2 connectors on, 9% had 3–5 and 10% had 6 or more. Prod rows carry no
`prefixTokens`, so size is read from each conversation's **smallest prompt**, which is
mostly the fixed prefix:

| Connectors on | Conversations | Smallest prompt, p25 | p50 | p75 |
|---|---|---|---|---|
| 0 | 1,073 | 6.9k | 6.9k | 8.0k |
| 1–2 | 3,844 | 13.6k | 15.5k | 22.3k |
| 3–5 | 559 | 24.5k | 33.2k | 47.2k |
| 6–9 | 252 | 45.3k | 60.5k | 88.7k |
| 10 or more | 346 | 77.9k | 110.0k | 149.0k |

- **An assistant's likely mix is 50–75k tokens of connectors.** Conversations with
  mail, calendar, tasks and drive, and at most three more, had a median smallest
  prompt of 59.7k (n = 35). With the learning system too it was 84.0k (n = 6, so only a hint).
- **Ten or more connectors is typically past Haiku 5.5's 100,000-token line** before
  the user has said much.
- **Conversations with six or more made 11% of calls and 24% of cache-write tokens.**

These are estimates: a first message or attachment is inside the smallest prompt, the
connector list is the conversation's last saved one, and a connector that was on but
not signed in loaded nothing. Per-connector figures from the same data were too
tangled to use, because people turn connectors on together.

### 2. What was considered

| Option | Verdict |
|---|---|
| **`find_tools` + `call_tool`** (the shape of Pydantic AI's `ToolBridge`) | **Chosen.** `toolConfig` is constant, definitions append to history, and it works for every source and model |
| Add found tools to `toolConfig` as they are found | No. `toolConfig` is the first segment of the prefix, so each find re-writes everything behind it |
| Anthropic's tool search, and mid-conversation tool changes | Not on our path: on `bedrock-runtime` both work through InvokeModel, not Converse |
| Strands' deferred tool loading (#5699) | TypeScript only. No Python implementation in 1.70.0 |
| Strands' code mode (`programmatic_tool_caller`) | Solves a different problem (§9) |
| Gateway search or Agent Registry | Possible later as the index behind `find_tools`. A registry of a few hundred tools doesn't need one |

### 3. What the model sees

**Always in `toolConfig`:**
- every first-party and injected tool the turn has today (memory, `report`,
  `ask_user_question`, documents). Only external MCP and Gateway tools can be left out
- each loop source's read call (`effective_required`), because every brief uses them
- the blueprint's `alwaysLoaded` refs. Three to five everyday calls is the target
- `find_tools` and `call_tool`, whose specs are constants, digest-pinned, and name
  no user, source or tool

**In the system prompt, one block:** the connected sources, by catalog name and
one-line description, and the instruction to look there before saying something
can't be done. It is rendered from the copy's **bindings**, in their order, never
from the live connections. So it changes only when the user edits Sources, which
re-writes the prefix today anyway. Without it the model has no reason to search.

**`find_tools(query, source?)`** returns up to five definitions: name, source,
description and input schema.
- The index is the agent's own registry, scored in process over names,
  descriptions, argument names and source names. Standard library only, no I/O,
  ties broken by name, so the same query gives the same bytes.
- It is bounded at about 3,500 tokens. Definitions that don't fit are listed by
  name; a schema is never cut short. One definition larger than the bound is
  returned alone.
- It joins `OFFLOAD_EXEMPT_TOOLS`: a preview in place of a schema defeats the call.
- No match returns the source names and says so, so the model can say what isn't connected.
- A source that failed its pre-flight is named as unavailable, never as "no such tool".

**`call_tool(tool, arguments)`** runs any registered tool except these two. An
unknown name, or arguments that don't fit the tool's schema, is an error result
that **carries the definition**. That repairs a wrong guess in one round, and
covers a definition that compaction has since dropped from history.

### 4. The swap

One `BeforeToolCallEvent` callback, `ToolBridgeHook`, at `HookOrder.SDK_FIRST`:

1. Return unless the call is `call_tool`.
2. Look the name up in the agent's registry. Unknown, or arguments that don't fit: set `cancel_tool`.
3. Set `event.selected_tool`, and **replace** `event.tool_use` with the real name
   and arguments under the **same `toolUseId`**. Never write into it: that dict is
   the block in history.

It runs first because the approval gate, OAuth consent and web-search defaults
judge the call by its name or tool. It is pure CPU and runs after the model has answered, so it
adds nothing before the first token.

**Leaving tools out.** `get_all_tool_specs()` on the agent's registry returns only
the always-loaded set. That is the one method the event loop, `CountTokens`,
context attribution, the prefix fingerprint, compaction's prefix estimate and the
handoff brief all read, so they all see what the model saw. Execution looks tools
up in the registry itself, so a hidden tool still runs. Strands has no public option
for this, so it is an override that each Strands bump must re-check, with a test
that a hidden tool is absent from the Converse request and still callable.
`get_all_tools_config()` is not filtered; Strands uses it for `tool_names` and trace spans.

**Tested 2026-12-23** on Strands 1.70.0 with a fake model and our real
`MCPExternalApprovalHook`, `HeadlessActionAudit` and `ToolConcurrencyPlugin`, on the
concurrent executor (a throwaway script, not in the repo):

| Check | Result |
|---|---|
| The approval card names the real tool; approve and resume runs it | Pass |
| Audit rows hold the real name, arguments, class and id | Pass |
| The catalog `source` stamp, which open loops are checked against, is on the id | Pass |
| Two bridged calls in one batch run; an unknown name errors alone | Pass |
| `toolConfig` is identical on every call, across the resume | Pass |
| History keeps `call_tool` and its original arguments | Pass |

Not tested: a real model, a real MCP server, an MCP form, or a sign-in pause.

### 5. What needs a change

`AfterToolCallEvent` hooks, the action audit and the interrupts see the real call.
**The stream and history see `call_tool`**, so anything that reads names there must
unwrap it. One shared function (`apis/shared/tools/bridge.py`) does that for Python.

| Reader | Without a change | Change |
|---|---|---|
| Harness tool trace (`harness/sse.py`) | `probe_from_run` refuses a frame whose names differ from the trace, so a watcher **never leaves a triage probe** | Unwrap the finished entry's name and input |
| Open-loop checks (`loop_updates.py`) | Match on id, source and nested input values, so they already hold | A test |
| SPA, TUI and iOS tool rows | Show "call_tool" | Unwrap live and on replay. An older iOS build shows the raw name, which is harmless |
| MCP App frames | The stream coordinator knows only `call_tool` when the block starts, so the App never mounts early, or at all | v1: a tool with a `ui://` resource is always loaded. Later: mount after the result, by the real name |
| `ToolLoopGuardHook` | Compares name and input from history, and the input names the tool | None |

### 6. Where the choice lives

A blueprint version gains two fields:
- `toolLoading`: `"all"` (the default, today's behaviour) or `"search"`
- `alwaysLoaded[]`: scoped refs (`server::tool`), at most ten, checked at publish like `loopSources`

Both are materialized on the copy at setup and adoption. **The mode is never worked
out from a live count**: a server that fails its pre-flight would change the count,
flip the mode and re-write the prefix.

- **Agent cache key.** The mode and the always-loaded refs join the key. Folded in
  only for `"search"`, so every other agent keys as before.
- **Pause and resume.** `PausedTurnSnapshot` carries both, so a resume rebuilds the
  `toolConfig` that paused even if the blueprint changed meanwhile.
- **Access.** `find_tools` searches the agent's registry, which binding resolution
  has already cut to what the user's role grants. There is no second access check.
- **No flag of its own.** It is an admin's choice whose default is today's behaviour,
  inside a feature that is already flagged (`PERSONAL_ASSISTANTS_ENABLED`). The
  Runtime branches on the copy, so it spends none of the V2 environment budget.

**A gain beyond tokens:** a connector that comes or goes no longer changes
`toolConfig`, unless one of its tools is always loaded.

### 7. What it doesn't fix

- **Connection time.** Every connected server is still pre-flighted (`tools/list`)
  when the agent is built. More connectors means a slower cold build. Connecting a
  server only when one of its tools is found needs a stored tool list, and is a
  separate design.
- **Large results.** The offloader still owns those.
- **Prompt injection.** Connector descriptions reach the model as they do today, only
  later. Approvals and `forbidden` are unchanged.

### 8. Proof before any blueprint uses it

`eval_harness.py` runs the `personal_assistant` family in two arms, `all` and
`search`, on Haiku 5.5, k=3, against the eval world plus a decoy source with 0, 50
and 150 extra tools. New cases: a task that needs a tool not loaded, one that needs
two sources, one no source can do, and a write that must ask first.

Proposed bars for `"search"`:
- No case that passes 3 of 3 with `all` falls below 2 of 3.
- Every open-loop case still closes, or stays open, correctly.
- No write runs without its approval.
- A cold run costs at least 50% less at the 150-tool size.
- The model searches before saying it can't, in every "tool not loaded" case.

If quality misses, the first levers are the source block's wording and a larger
`alwaysLoaded`. If it still misses, `"all"` stays: when cost and quality conflict,
quality wins.

### 9. Code mode, for the record

Strands' `programmatic_tool_caller` still sends every tool's definition, so it
doesn't address this problem. It would save rounds and keep bulky results out of
context. Three things block it here, each checked against 1.70.0:

1. **It deadlocks under `CONCURRENT_TOOL_EXECUTION_ENABLED`.** The script is not
   read-only, so it holds `ToolConcurrencyPlugin`'s lock while an inner call that is
   also not read-only waits for it. Reproduced with a stand-in that copies Strands'
   inner-call path.
2. **Inner calls can't pause.** One that needs approval gets an error.
3. **Inner calls never reach the stream**, so open-loop checks and triage can't see them.

It could return as a read-only tool for bulk reads once 1 and 3 are solved.

### 10. PR plan

| PR | Scope |
|---|---|
| **TS.0: size it** (gate passed 2026-12-23) | The gate was about 10k tokens; prod puts a realistic assistant at 50–75k (§1). Still useful: exact sizes per connector with CountTokens, to choose `alwaysLoaded` |
| **TS.1: the bridge** | The two tools, `ToolBridgeHook`, the registry override, the offload exemption, `bridge.py` and the harness unwrap. Reachable only from tests |
| **TS.2: clients** | Unwrap in the SPA, TUI and iOS. Ships before TS.3, so no user sees "call_tool" |
| **TS.3: the blueprint field** | `toolLoading` and `alwaysLoaded`: publish checks, copy, cache key, snapshot, source block, editor |
| **TS.4: the proof** | The decoy source, the new cases, both arms, and the decision |

### 11. Open questions

1. **Does Bedrock accept a history whose `toolUse` names are gone from
   `toolConfig`?** It matters when a copy moves to `"search"` mid-thread. Test on dev in
   TS.3; if not, the switch waits for the thread's nightly rotation.
2. **Argument checks.** `jsonschema` is in `uv.lock` only through other packages.
   Either make it a direct dependency, which needs approval, or check only required
   and unknown argument names. Recommendation: the second, since the server validates anyway.
3. **Ordinary Agents and chat.** The bridge isn't specific to assistants. A chat turn
   stays warm more often, so each one saves less, but the 10% of prod conversations
   with six or more connectors write 24% of the cache-write tokens (§1). Decide after TS.4.

## Related

- `docs/specs/personal-assistants.md` §3.1, §5 — the blueprint and the copy the design extends
- `docs/specs/quiet-watcher-triage.md` — the probe the harness unwrap protects
- `project_gateway_3lo_listing_mode` — `DEFAULT` co-gates 3LO + semantic search
- `project_issue419_gateway_target_registration`
- `project_context_attribution_prototype` — `toolTokens` partition is the measurement
- `project_skills_registry_tool_binding` — Registry for governance/discovery over bound tools
- `docs/specs/admin-skills-rbac-tool-binding.md` — the RBAC/curation posture Registry approval maps onto
