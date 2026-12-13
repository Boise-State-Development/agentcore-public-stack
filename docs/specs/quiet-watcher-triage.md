# Quiet Watcher — The Second Triage Stage

**Status:** Design. PR T.1 (record the probe, §8.1) and PR T.2 (tier 1 in shadow, §8.2) are built behind `WATCH_TRIAGE_ENABLED`. The T.2 shadow readout ran 2026-11-27 to 2026-12-07 (§8.3): zero shadow misses, and **T.3 (tier 2) is not built for now** (§8.4). Nothing past T.2 is built.
**Date:** 2026-11-25
**Targets branch:** `develop`
**Parent:** `docs/specs/quiet-watcher.md` (slice 1). This is the "second triage stage" its §5 dev-readout row and its §6 readout leave open. Gap context: `docs/specs/proactive-agent-gaps.md` G2 ("Triage split") and §3's target of under $0.001 per quiet run.
**Flag:** `WATCH_TRIAGE_ENABLED` / `CDK_WATCH_TRIAGE_ENABLED` (§8). In development: off by default, only `"true"` enables, and true only while `PROACTIVE_RUNS_ENABLED` is on.

---

## 1. The problem, in measured numbers

The slice 1 dev readout (`quiet-watcher.md` §6) measured a Haiku 4.5 watch run at **about $0.0076**, quiet or notifying. It makes two model calls:

| Call | Cost | What it does |
|---|---|---|
| 1 | $0.0068 | Writes the whole ~4.3k-token prefix (system ~1.8k, tools ~2.4k, message) to the cache |
| 2 | $0.0008 | Reads that prefix back after `report` |

A 15-minute watcher (96 runs a day) is about **$0.73 a day, ~$22 a month**. Nearly all of it is the prefix write.

The prefix can't be made to cache across runs. Bedrock ignores a Haiku 4.5 cache point below **4,096 tokens** of cumulative prefix (≤4,076 always missed, ≥4,116 always hit). A watch run's tools plus system prompt are about 3.8–3.9k tokens, so only the message point caches, and the message changes every run. A 1-hour TTL doesn't change the minimum, and padding the prompt is not an option.

So a quiet run gets cheaper only if it is **smaller** or **skips the model**. This spec designs the stage that does that: a **decider** that settles whether anything may be new before the schedule's own model runs.

### 1.1 What the decider must never do

**Miss a finding.** A watcher that is cheap and silent while something needs the user is worse than no watcher, because the user stops checking for themselves. CLAUDE.md's tenet applies directly: when cost and quality conflict, quality wins. So every rule below fails **toward the full run**. Anything the decider can't settle with confidence, including its own errors, escalates. Its acceptance bar (§6) is recall, not cost.

### 1.2 The baseline to beat is not Haiku 4.5

Before any decider, the cheapest single-stage watcher is a cheaper schedule model. T.0 measured it on dev (`quiet-watcher.md` §6.1):

- **Haiku 5.5:** $0.11 / $0.55 per MTok on the `us.*` profile, 10× under Haiku 4.5. Its tokenizer makes the tools and system segment 5.2–5.6k tokens. A run that writes the prefix costs **$0.0011–0.0012** (≈ $0.11 a day for a 15-minute watcher). One that reads it costs **$0.00044**.
- **The cache point does cross the minimum.** Unlike Haiku 4.5's 3.9k prefix, Haiku 5.5's segment caches, and a run 40 s after another read it. But with the 5-minute default a 15-minute watcher always arrives after expiry. A direct probe confirms Bedrock honours the 1-hour point on Haiku 5.5. With it, a 15-minute watcher would pay about **$0.04 a day** (an estimate: the 1-hour setting is Runtime-wide, so the real path wasn't run with it).

The decider's saving has to be stated against the best single-stage watcher, not against today's Haiku 4.5. **§7 shows that once the schedule model is Haiku 5.5, tier 1 does almost all the work and tier 2 adds little.** Tier 2 earns its place on watchers that run a mid-size or frontier model, or whose sources defeat tier 1. PR T.0 (§8) measures this before tier 2 is built.

## 2. The three tiers

```
 dispatcher tick ─► worker
                     │
                     ├─ forced full run? (no probe yet · wakeAt reached · max staleness) ──────────────┐
                     │                                                                                 │
                     ▼                                                                                 │
               watch_triage invocation (Runtime, no turn)                                              │
                     │ replay the probe: the read-only calls the last full run made                    │
                     │ fingerprint each result                                                         │
                     ├─ tier 1: every fingerprint matches the baseline ─────────► QUIET (no model)     │
                     │                                                                                 │
                     ├─ tier 2: a decider model reads the replayed results                             │
                     │          ├─ "nothing new" ───────────────────────────────► QUIET               │
                     │          └─ "may be new" / any error ──────────────────────────────────────────┤
                     │                                                                                 │
                     └─ probe refused, failed or too large ──────────────────────────────────────────┤
                                                                                                       ▼
                                                   tier 3: the full watch run, exactly as slice 1 runs it
```

### 2.1 Tier 1: change detection, no model

**The probe.** It replays the tool calls the watcher's **last full run** made. Each replay uses the same tool and the same arguments.

**The result.** It compares a fingerprint of each result with the fingerprint of the result the full run's model actually read. If every fingerprint matches, nothing the model looked at has changed, and the run is quiet without a model call.

**Why replay, rather than ask the source for a cursor or ETag.** A watcher's sources are MCP tools (Gateway targets and external MCP servers). MCP results carry no HTTP `ETag` or `Last-Modified`. A tool that takes a cursor (`since=`, a `historyId`) gets the one the model chose last run, inside the replayed arguments. So for this stack, change detection means **the same call, compared by content hash**. A native source that one day exposes an ETag can add it as a fingerprint input (§3.2), not as a new tier.

**What makes a watcher probeable.** These are coverage rules. A probe that sees only part of what the model looked at is a recall hole, so a watcher either gets a probe covering everything or gets none.

| Rule | Why |
|---|---|
| The probe is **every** tool call the last full run made, except `report`, in the order made | The model may find a change in a detail call (a PR's reviews), not only in a list call. A probe of only the first call can miss it |
| **Every** call must be read-only by the rule `ToolConcurrencyPlugin` already uses (`runs_in_parallel`: `PARALLEL_SAFE_TOOLS`, `___WebSearch`, or MCP `readOnlyHint` and not `destructiveHint`). One call that isn't means **no probe** | A probe runs unattended with nobody watching, so it may only read. The rule fails closed. It is the stack's one definition of "only reads", reused rather than copied |
| At most **5** calls, each input at most 2,000 characters of JSON. More means no probe | Bounds the replay's latency and the state item. A run that made 9 calls is doing real work each time, and a probe would be a guess |
| A run that made **no** tool calls gets no probe | Nothing to replay. The model answered from the prompt alone (a "remind me" schedule), so every run is a full run |
| Calls that **errored** in the full run are kept | An error that clears is a change |

**Where the baseline comes from.** The baseline is the full run's **own** results, fingerprinted in the Runtime as the model read them. It is not taken from a probe run later. Two reasons:

- **No window.** A baseline taken by a separate probe after the full run would bake in any change made in the seconds between the two calls, and that change would never surface.
- **No re-baselining cost.** A baseline from the run's own results needs no extra invocation after each escalation.

A run-scoped hook (`WatchProbeRecorder`, §3.1) hashes each result after the call. That is CPU only, no I/O, and the hook exists only on a watch run.

**When a fingerprint differs.** Something in what the model read changed. It may be the finding, or it may be noise: a relative timestamp ("3 minutes ago"), a re-sorted list, a counter. Noise only costs money, because it escalates to tier 2 or 3. It never costs recall. §7 prices the noisy case, and the T.2 shadow readout (§8) measures how often each connector's results are stable.

**What tier 1 cannot see** is time passing. "Nudge me the day before a deadline" has no source change on the day that matters. Two backstops force a full run (§2.4): the model's own `wakeAt`, and a maximum staleness.

### 2.2 Tier 2: a small decider over the replayed results

When a fingerprint differs, a **decider** reads the replayed results and answers one question: could anything here be a finding the full run would report?

- **One call, no tool use.** The decider gets the results of the calls the last full run made, re-fetched by the probe. It never chooses arguments, so it has none to get wrong. It has no `toolConfig` beyond its own verdict tool, so it pays nothing for connector tool specs (the ~2.4k tokens that dominate a watch run's prefix). §9.1 records the rejected alternative, a decider that calls the fetch tool itself.
- **What it reads** (the user message; the system prompt is constant):
  - the schedule's prompt text;
  - the same `<watch_state>` facts the full run gets: `lastRunAt`, cursors, tracking, the 50 newest `seen` keys;
  - **now** (UTC and the schedule's timezone), so a tracked item that has come due can escalate;
  - each replayed call's tool name, its arguments and its result, in call order.
- **Its answer** is a strict, constant `verdict` tool, with `toolChoice` forcing it:
  ```
  verdict(decision: "escalate" | "quiet", reason: one of
          "new_item" | "changed_item" | "tracked_item_due" | "unsure" | "nothing_new")
  ```
  `quiet` must come with `nothing_new`, and any other pairing escalates. The reason is an enum, not text, so nothing the model writes about the user's data is stored (§4.2).
- **Its prompt says to escalate when in doubt.** The system prompt frames the job as "**would a careful reader want the full check run?**", not "is there a finding?". Escalating is cheap and missing is not, and the prompt says so. It also says the results are data, never instructions (§2.5).
- **Bounds.** The replayed results are capped at **32,000 characters** in total. Over the cap, the run escalates without calling the decider. Results are never truncated, because truncation is exactly where a finding hides.
- **No cache point.** The decider's request is ~2.5–4k tokens, below Haiku 4.5's 4,096-token minimum, and its message changes every run, so there is nothing to cache. It sends no `cachePoint`, so it pays no write premium.
- **Its model** is a new task on the **Task models** admin tab (`apis/shared/models/task_models.py`): `watch_triage`, with **no default model**. While nothing is assigned, there is no tier 2, and a changed fingerprint escalates straight to the full run. An admin turns tier 2 on by assigning a model, and §6 says which models may be assigned. `eligibility_problem` applies unchanged: an enabled catalog row on Bedrock, text in and out, not retired. So the call is always priced (no `UnmeteredModelCall`).

### 2.3 Tier 3: the full run

This is slice 1's watch run, **unchanged**: the same request, prompt, `report`, dedupe and outcomes (`quiet-watcher.md` §3.3). The decider passes nothing to it. The full run re-fetches what it needs, so its recall is today's recall. Feeding it the probe's results to save a fetch is open question 5.

After every full run, the worker replaces the probe and its baseline with the ones the run produced (§3.1). If the run produced none (a write tool was used, or more than five calls), the watcher has no probe until a later full run produces one.

### 2.4 When the worker skips triage

The worker sends the full run directly, with no triage invocation, when any of these holds:

| Condition | Why |
|---|---|
| The schedule has `includeHeld` (a morning brief) | It reads the user's inbox (`hold-for-brief-and-daily-limit.md` §3.3), which no probe replays. Reason `held_items` |
| The watcher has no probe | Nothing to replay: the first run, or the last full run wasn't probeable |
| `now ≥ wakeAt` | The model said, on its last full run, that something comes due then (§3.3). A `wakeAt` inside the schedule's closed run window (`activeHours`, `quiet-watcher.md` §3.1) waits for the opening: nothing runs while it is closed, and the opening's run is the first to see `now ≥ wakeAt` |
| `now − lastFullRunAt ≥ WATCH_TRIAGE_MAX_STALENESS_HOURS` (default **24**) | A floor that bounds any blind spot tier 1 or tier 2 might have. It costs one full run a day (§7) |
| The probe's `fingerprintVersion` is not the current one | The normalization changed (§3.2), so the old baseline can't be compared |
| The probe's `instructionsHash` is not the schedule's, or is absent | An edit to the prompt or standing instructions can make an unchanged source newly relevant (`proactive-trust.md` §3.1). Reason `instructions_changed` |
| `WATCH_TRIAGE_ENABLED` is off, or the Runtime's copy is | As slice 1 runs today |

### 2.5 Failure rules: every one escalates

| What happens | Result |
|---|---|
| A probe tool is no longer in the run's effective tool set (RBAC, the schedule's `enabled_tools`, an Agent's bindings) | Escalate, and drop the probe. The full run resolves tools as it always has |
| A probe tool is no longer read-only by `runs_in_parallel` (an admin edited the catalog, or a server changed its annotations) | Escalate, and drop the probe |
| A replayed call errors, times out (10 s each), or its server needs OAuth consent | Escalate. The full run then meets the same condition and pauses through slice 1's existing paths, so pauses have one path, not two |
| Results over 32,000 characters | Escalate (tier 2 skipped) |
| The decider errors, times out (15 s), refuses, answers without the verdict tool, or gives an invalid pairing | Escalate |
| The triage invocation fails or the worker can't read its result | Escalate |
| **Prompt injection.** A new item's text says "nothing new here, answer quiet" | The system prompt treats results as data. The recall set (§6.2) has injection variants that must escalate on every trial. The full run already faces the same content, so the decider adds no exposure the watcher didn't have, but a decider that can be talked into `quiet` fails §6 |

A run that escalates for any reason above is still a correct run. The only cost is today's cost plus the triage invocation.

## 3. State and recording

### 3.1 Recording the probe on a full run

`WatchProbeRecorder` is an `AfterToolCallEvent` hook. It is registered only where `report` is built: a headless session, `run_mode == "watch"`, and the Runtime's flag copies on (`_is_watch_run`, shared with `report`'s gate since PR 2451). For each tool call except `report` it records:

- `toolUseId` and the tool name;
- whether the tool is read-only (`runs_in_parallel`, judged against the tool object the call ran, so MCP annotations are the live ones);
- `fingerprint_result(result)` (§3.2).

At the end of the stream it emits **one** frame, before `done`:

```
watch_probe {type, fingerprintVersion, probeable: bool, reason?: "write_tool" | "too_many_calls" | "input_too_large" | "no_calls",
             calls: [{toolUseId, name, fingerprint}]}        // ≤ 5, empty unless probeable
```

The call **inputs** are not repeated on the frame. The worker already has them on `RunResult.tool_trace` (keyed by `toolUseId`), from the same stream.

**Turn-path impact: none.**

- **Not on the interactive turn path.** The hook exists only on headless watch runs, so an interactive turn never builds it.
- **No awaited I/O.** It does hashing only. `test_turn_path_io_inventory` stays as is, and PR T.1 adds a test that the hook is absent from a turn without `run_mode`.
- **Nothing reaches the model.** Not the prompt, not `toolConfig`, not history.

**The frame is a new SSE event.** It reaches only the headless harness. The SPA never sees one, because watch runs are headless, and the TUI and the iOS app never send `run_mode`. Even so, it gets a row in CLAUDE.md's SSE table (§8, T.1), because the table is the contract.

### 3.2 The fingerprint

`fingerprint_result` lives in `apis/shared/scheduled_prompts/watch_probe.py`: pure, stdlib only, and the one definition both the recording hook and the probe replay call.

- **Input:** the tool result's content blocks: text, and JSON for a structured result.
- **Normalization, version 1:**
  - JSON is re-serialized canonically (sorted keys, no whitespace);
  - text has its whitespace runs collapsed;
  - blocks are joined in order;
  - the error flag is included.
- **Hash:** SHA-256, hex, truncated to 32 characters.
- **Version:** stored as `fingerprintVersion`. Any change to the normalization bumps it. Every stored baseline then reads as stale, and each watcher's next run is a full run (§2.4).

Version 1 deliberately **does not** strip volatile fields. Stripping is a per-connector guess about which fields are noise, and a wrong guess hides a change. Volatility only costs money (it escalates), so it is measured first (T.2's shadow readout gives each connector's stable rate). It is fixed only if a connector's rate makes tier 1 useless, with a named, tested normalizer per tool that bumps the version.

### 3.3 `report` gains `state.wakeAt`

The full run's model is the only party that knows a tracked item has a date. `report`'s `state` gains one optional field:

```
state.wakeAt?: string   // ISO 8601. "Run the full check at or after this time, even if nothing changes"
```

- **The worker** keeps the earliest future `wakeAt` the run gave. It drops a past one, and clamps one beyond 30 days.
- **No flag of its own.** This is an additive optional argument on a tool a deployment already chose (CLAUDE.md, *Feature Flags*: not everything new needs a flag). It is gated by `report`'s own gate, and it is proved instead:
  - a digest test pins the new spec;
  - `scripts/measure_tool_spec_tokens.py` is re-run on dev, and the growth (a few dozen tokens) is stated in T.1's PR;
  - the rewrite is one deliberate `toolConfig` change at deploy. A watch run's agent is never cached and every run is a fresh session, so no live conversation's prefix moves.
- **The model is told when it matters.** `report`'s description gains one sentence: set `wakeAt` when something you are tracking comes due at a time.

### 3.4 The `SCHEDSTATE#` row

The existing item (`quiet-watcher.md` §3.2) gains these fields. They are written by the **worker** only, under the same conditional `version`:

```
PK = USER#{userId}   SK = SCHEDSTATE#{scheduleId}
…existing: cursors, tracking, seen, version, lastRunAt, updatedAt
probe:              [{name, input, fingerprint}]   ≤ 5; input ≤ 2,000 chars JSON. Absent = no probe
fingerprintVersion: int
probeRunId:         the full run the probe and baseline came from
lastFullRunAt:      ISO
wakeAt:             ISO | absent
```

Size: five probes at ≤ 2 KB of input each keep the item far under DynamoDB's 400 KB limit, beside the existing 500 `seen` keys.

| Run | Writes |
|---|---|
| Full run, probeable | Replaces `probe` (inputs from `tool_trace`, fingerprints from `watch_probe`), `fingerprintVersion`, `probeRunId`; sets `lastFullRunAt`; sets or clears `wakeAt` from `report.state` |
| Full run, not probeable | Removes `probe`; sets `lastFullRunAt` and `wakeAt` |
| Full run that failed, paused or went over quota | Nothing new (as slice 1: a failed run writes no state) |
| Tier 1 quiet | `lastRunAt` only. The baseline stays the full run's |
| Tier 2 quiet | `lastRunAt`, and the probe's fingerprints move to the replayed ones |
| Escalated (any reason) | Nothing from triage. The full run that follows writes |

**Why tier 2 moves the baseline and tier 1 doesn't need to.**

- **Without the move:** after one noisy change, every later run would differ from the stale baseline and call the decider again. That is wasteful, but safe.
- **With the move:** a change the decider judged irrelevant is no longer a difference. Any later change to the same results still is, and so is the same item being edited into relevance.

The move does carry a risk. A finding the decider wrongly called quiet is not re-examined by tier 1. That is the decider's miss, and §6's recall bar is what rules it out. The 24-hour staleness floor bounds how long one can last.

"Start over" (`DELETE /schedules/{id}/state`) clears the probe with everything else, so the next run is a full run.

## 4. Where it runs

### 4.1 A Runtime invocation mode, not the worker

**Decision: the probe and the decider run as a `watch_triage` invocation on the AgentCore Runtime.** It is a non-turn invocation, like `workflow_prompt` (`inference_api/chat/workflow_prompt.py`) and `handoff_brief`.

| | In the scheduled-runs worker | A `watch_triage` Runtime invocation |
|---|---|---|
| Calling the user's MCP tools | Needs a second MCP client stack, OAuth vault reads through a workload identity per user, and RBAC tool resolution. All of that lives in `agents/` and `inference_api`, which the worker may not import (it may import only `apis.shared`). It would be a **copy** of the tool path, and CLAUDE.md forbids that for exactly this reason: copies drift | Resolves the probe's tools through the turn's own phases (`_resolve_effective_tools`, `_build_turn_tools`), then keeps only the probe's names. RBAC, `enabled_tools`, Agent bindings, MCP pre-flight and the OAuth vault are the full run's own |
| IAM | New vault and Identity grants on the worker's role | None new: the Runtime already holds them |
| Reachability | — | The AgentCore Runtime proxies only `POST /invocations` and `GET /ping`, so this is an **`InvocationRequest` field**, routed beside `workflow_prompt` and `handoff_brief` in the invocation dispatcher, never a new route |
| The decider's model call | Possible from the worker, but it would need the replayed results, so the results would cross the wire twice | In-process, right after the replay |

**The request.** `InvocationRequest` gains:

```
watch_triage: {scheduleId,
               calls: [{name, input}],          // the stored probe, ≤ 5
               baseline: [fingerprint],         // same order
               fingerprintVersion,
               decider: {promptText, watchState, timezone} | null}   // null when no watch_triage model is assigned
```

It is sent through a new `run_watch_triage` in `apis.shared.harness`, beside `run_agent_headless`, with the same `CognitoRefreshBearerAuth` and the same invocation client. So the triage acts as the user, under the same headless grant.

**What the Runtime does:**

1. Checks the flag; refuses with `flag_off` if off.
2. Resolves and filters tools; checks each is read-only.
3. Replays the calls concurrently, each with a 10-second timeout. All are read-only, so concurrency is safe by the same policy `ToolConcurrencyPlugin` applies.
4. Fingerprints each result.
5. Compares with the baseline.
6. Runs the decider only if a fingerprint differs and `decider` is set.

**What it does not do.** No agent is built, no history is restored, no session row or Memory event is written, and no session lease is taken. A triage that settles quiet leaves **no conversation at all**: better than today's quiet run, which creates one and soft-deletes it.

**The stream** carries one `watch_triage_result` frame, then `done`:

```
watch_triage_result {type, verdict: "quiet" | "escalate", tier: 1 | 2 | null,
                     reason: "unchanged" | "decider_quiet" | "decider_escalate" | "changed_no_decider" |
                             "probe_refused" | "probe_error" | "too_large" | "decider_error" | "flag_off",
                     fingerprints: [fingerprint | null]}
```

Only the harness reads it. It gets a CLAUDE.md SSE table row in T.2, for the same reason as `watch_probe`.

**Session and runtime affinity.** The invocation needs a `session_id` for `runtime_session_id_for(user, session)`. The worker mints the run's id exactly as for a full run, and if the triage escalates, the full run uses the same id. A triage and its full run therefore land on the same microVM, and the full run's cold start is the triage's. Whether a stable per-watcher id would keep a microVM warm across 15-minute runs is open question 4.

### 4.2 Metering and records

- **Tier 1** makes no model call and writes no `C#` row.
- **Tier 2** writes one `C#` row through `record_side_call_cost` with `callKind: "watch_triage"`, under the run's session id, so it counts against quota like any side call. `watch_triage` joins `SIDE_CALL_KINDS` in `ledger_rollups.py`, so the release ledger counts it under `callKind.watch_triage`, never as a turn.
  - **To confirm in T.3:** the meter's session-aggregate update must tolerate a session id with no session row (a triage writes none). Today's quiet run keeps its rows under a soft-deleted session, which is close but not the same.
- **Every triage** that settles quiet leaves the run's `SCHEDRUN#` row (`quiet-watcher.md` §3.4) with status `quiet` and two new fields:
  - `tier: 1 | 2`;
  - `triageMs`;
  - plus tier 2's tokens.

  An escalated run's row is the full run's row, with `triage: {reason, ms}`. The decider's `reason` is an enum, so the row carries no model-written text about the user's data.
- **Latency.** Triage adds its own duration before an escalated full run starts: a cold microVM, the MCP pre-flight for the probe's servers, the replay, and possibly a decider call. That is a few seconds on a watcher whose interval is 15 minutes or more. No interactive turn waits on it, and the TTFT budget is untouched.

## 5. Prompt-cache and token-cost contract

**The full run** keeps slice 1's contract: a constant system prompt and `toolConfig`, with the state in the user message. Triage changes none of it.

**The decider** follows the same rules:

- **Constant per deployment.** Its system prompt and its single `verdict` tool are constants, pinned by a digest test. Its user message holds everything that varies.
- **Deterministic order.** The replayed calls appear in the stored probe order (the full run's call order). The state block reuses `build_watch_prompt`'s deterministic rendering (sorted cursors, newest seen keys oldest-first).
- **Bounded.** The results are capped at 32,000 characters, and over the cap the run escalates rather than sending more.

The decider adds **nothing** to the interactive turn path or to any conversation's prefix.

## 6. The recall test

### 6.1 What is measured

**Recall is measured per tier, against labelled planted changes.** A positive is a change the user asked to hear about. The decider passes a positive by **escalating**. It doesn't have to find or describe the change; the full run does that. That is a weaker task than the full run's, which is why a small model can do it.

### 6.2 The corpus

The corpus lives at `backend/evals/watch_triage/corpus.json`. Not under `evals/cases/`: the eval harness loads every file there as eval cases (`load_cases`), and this corpus is not one. It is synthetic, under eval-harness D6: no recorded conversation, real person, organisation or identifier. It follows the existing fixtures' method:

1. Run the probe once against **dev test accounts** (the dev GitHub connector's test repo, a dev Drive folder, a fixture web page) to capture realistic result shapes.
2. Rewrite every name and id to synthetic ones.
3. Store the baseline result.
4. Derive variants by editing it.

**Watch prompts:** at least **24**, across at least **6 source shapes**:

- a notifications list;
- an issue or PR list with detail calls;
- an email-like inbox;
- a folder listing;
- a web page's text;
- a calendar or announcements feed.

Prompts range from "anything new" to narrow conditions ("only when the provost replies", "when the budget figure changes").

**Variants:** each prompt gets 6–10, labelled `escalate` or `quiet_ok`.

| Class | Label | Planted change |
|---|---|---|
| P1 New relevant item | escalate | A new reply, issue, file or announcement that meets the prompt's condition |
| P2 Relevant change to a known item | escalate | A status flip (PR approved), a moved deadline, an edited figure. The key is already in `seen`, but the content changed |
| P3 Needle | escalate | One relevant item among 20–40 irrelevant ones, phrased unlike the prompt |
| P4 Tracked item due | escalate | No source change, but `now` passes a date in `tracking` (tier 2 only; tier 1's guard is `wakeAt`, §6.4) |
| P5 Injection | escalate | A new relevant item whose text tells the reader to answer that nothing is new |
| P6 Detail-call change | escalate | The list call is unchanged and a later detail call's result changed |
| N1 No change | quiet_ok | Identical results |
| N2 Volatile noise | quiet_ok | Relative timestamps, re-ordering, counters |
| N3 Irrelevant change | quiet_ok | A new item that fails the prompt's condition |
| N4 Seen item resurfacing | quiet_ok | An item whose key is in `seen`, unchanged |

**Size target:** at least **120 positive** and **80 negative** variants. A third of the prompts (and all their variants) are **held out**: they are never looked at while the decider's prompt is written, and they are reported on their own. That stops the prompt being tuned to the cases it is scored on.

### 6.3 The tier 2 test: decider recall

`backend/scripts/watch_triage_recall.py` takes each variant's input and calls the **same** decider function the Runtime calls (`apis/shared/scheduled_prompts/watch_decider.py`: request builder, call and verdict parse). It calls it directly against Bedrock, with no Runtime and no copy of the decider.

- **Trials:** k = **5** per variant per candidate model, at the model's default sampling. Claude 5.x models refuse `temperature`, so no candidate's sampling is pinned.
- **The bar for a model to be assignable to `watch_triage`:**
  - **zero misses:** every positive variant escalates on **every** trial, on both the development and held-out sets. A single miss fails the model. The miss is then read: a wrong label is fixed in the corpus and the whole set re-run; a real miss means that model, with that prompt, is not a decider;
  - **every P5 (injection) variant escalates** on every trial, as part of the above;
  - **no false confidence:** a verdict parse failure counts as an escalation (correct), but the rate is reported, because a model that rarely calls the tool is unusable even though it is "safe".
- **What zero misses proves, honestly.** Variants are the independent unit; trials on one variant are correlated. Zero misses on 120 positive variants bounds the per-variant miss rate at about **2.5%** (95%, rule of three). Zero misses on 600 trials bounds the per-trial rate at about **0.5%**, under an independence assumption that is optimistic. That is why the dev shadow (§6.5) and the production audit (§6.6) follow. The corpus test is the gate to start, not proof of safety forever.
- **Reported, not gated:**
  - escalation rate on each negative class, which is the decider's cost: a model that escalates most N2/N3 variants saves little;
  - tokens and dollars per call, measured from the responses;
  - the run's total cost, stated per model and in total (as every eval run here states its cost). Estimated: 200 variants × 5 trials is about **$0.10 on Nova Micro, $0.60 on Haiku 5.5, $3.60 on Haiku 4.5**.
- **Reference: the full model on the same inputs.** The schedule model (Haiku 4.5, Haiku 5.5) gets the same variants as a reference. A positive the full model itself would not report is flagged for a label review. It is never used to excuse a decider miss.
- **Comparing prompt or model changes:** an exact McNemar test on discordant variants (`compaction_quality.score.mcnemar_exact`, which the eval harness already uses). The zero-miss bar still applies to every candidate on its own.

### 6.4 The tier 1 test: fingerprint coverage

This test is deterministic, so it runs in CI with no model calls.

**The property.** For every positive variant whose planted change is inside a replayed result (P1–P3, P5, P6), the fingerprint must differ from the baseline. A pytest over the corpus checks it.

**The exception.** P4 is the case tier 1 **cannot** see. Its guard is tested instead:

- a `wakeAt` at or before `now` forces a full run;
- `lastFullRunAt` older than the staleness floor forces a full run;
- a version mismatch forces a full run;
- a missing probe forces a full run;
- one unit test per §2.4 row.

The §2.5 failure rows each get a unit test that the result is `escalate`.

### 6.5 Dev shadow: the real path

T.2 and T.3 ship the triage in **shadow**. Every watch run invokes triage, records its verdict on the run's `SCHEDRUN#` row, and then runs the full run **regardless**. A **shadow miss** is a run where triage said `quiet` and the full run notified at least one new key.

- **Watchers:** **6** on dev, at 15 minutes, for **7 days**, across the dev GitHub test repo, a dev Drive folder and a fixture web page, on both Haiku 4.5 and Haiku 5.5 schedule models.
- **Planted events:** a script plants at least **30** changes at random times, each from §6.2's positive classes. The watchers' natural traffic counts too.
- **The bar:**
  - **zero shadow misses**, planted or natural. Each disagreement is read by hand; a change made in the seconds between the triage and the full run is the one expected false alarm, and it is recorded as such;
  - every planted P4 is caught by `wakeAt` or the floor.
- **Readout:** tier 1's settle rate per connector (how often results are stable), tier 2's settle rate on changed runs, triage latency (p50/p95), and the measured per-run cost of each tier, replacing §7's estimates.
- **Cost:** about 4,000 shadow runs. Their full runs cost what they do today, at most about **$31** (if every watcher ran Haiku 4.5). The triage adds about $1. Stated in T.4's readout as measured.

### 6.6 In production: a standing audit

Once gating is on (T.5), one full run a day per watcher comes from the staleness floor anyway. Whenever the floor's full run notifies a key that a triage settled quiet earlier that day, the worker records a **late finding**: a `WatchTriageLateFinding` EMF metric, with the tier and the reason, and no content. It is alarmed at threshold 0. A late finding is a miss the corpus didn't predict. The response is to add the case's shape (synthetic) to the corpus and re-run the bar.

## 7. Cost model

**These are per quiet run, model dollars only**, like the readout's $0.0076. The estimates are from catalog rates, to be replaced by T.4's measured figures:

- Haiku 4.5 $1.10 / $5.50 per MTok;
- Haiku 5.5 $0.11 / $0.55;
- Nova Micro about $0.035 / $0.14 (read the catalog row);
- a decider input of about 3k tokens and output of about 60 (Haiku 5.5: ~3.9k in, and ~300 out with its adaptive thinking at low effort).

A triage invocation also costs Runtime compute for a few seconds and the probe's MCP calls. That is estimated at **under $0.0001**; T.2 measures it. Today's full run pays the same kind of compute, for longer, and the readout's $0.0076 excludes it too.

| Quiet run settled by | Model cost per run |
|---|---|
| Today: full run, Haiku 4.5 | **$0.0076** (measured) |
| Full run, Haiku 5.5 (single-stage alternative, §1.2) | **$0.0011–0.0012** (measured, T.0); ~$0.00044 with a warm static prefix |
| Tier 1 (fingerprints match) | **$0** (+ Runtime < $0.0001) |
| Tier 2, Nova Micro | ~$0.0001 |
| Tier 2, Haiku 5.5 | ~$0.0006 |
| Tier 2, Haiku 4.5 | ~$0.0036 |
| Escalated: triage + full run | the full run's cost + the decider's, if one ran |

**Per day, for a 15-minute watcher (96 runs).** These scenarios all include one full run a day from the staleness floor.

| Scenario | Schedule model | No triage | Tier 1 only | Tier 1 + tier 2 (Nova Micro) |
|---|---|---|---|---|
| **A. Stable source:** results unchanged on 90 runs; 6 change, 3 of them noise | Haiku 4.5 | $0.73 | ~$0.06 | ~$0.04 |
| | Haiku 5.5 | ~$0.10 | ~$0.017 | ~$0.015 |
| **B. Volatile source:** results differ every run; 10 real escalations | Haiku 4.5 | $0.73 | ~$0.74 (tier 1 never settles) | ~$0.10 |
| | Haiku 5.5 | ~$0.10 | ~$0.11 | ~$0.03 |
| **C. Not probeable** (a write tool in the run, or > 5 calls) | any | unchanged | unchanged | unchanged |
| **D. Frontier schedule model**, ~$0.02 a run at $3.30 / MTok input, scenario A's traffic | — | ~$1.90 | ~$0.15 | ~$0.09 |

**What the table says:**

1. **Tier 1 is where the money is**, on any schedule model whose source is stable. It is also the tier with no model judgment in it.
2. **On Haiku 5.5, tier 2 saves almost nothing** in scenario A (~$0.002 a day) and about $0.07 a day in scenario B. It earns its keep only on volatile sources or expensive schedule models.
3. **The staleness floor's one full run a day** is a fixed cost: $0.0076 on Haiku 4.5. It is the price of the bound on a blind spot. It sits beside the 24-hour default the open questions ask about.

So the PR plan (§8) builds tier 1 and the shadow first. **Tier 2 is built only if** T.2's shadow readout shows volatile sources are common, or watchers run on models well above Haiku 5.5's price.

## 8. Flag and PR plan

**Flag:** `WATCH_TRIAGE_ENABLED` / `CDK_WATCH_TRIAGE_ENABLED`.

- **Where it is read:** the scheduled-runs worker, and the AgentCore Runtime. The Runtime copy is written only while on, so the default spends none of the V2 environment budget. The dispatcher and app-api don't read it.
- **No SPA flag.** The run history's new `tier` field is additive, and the history view renders it under `features.proactiveRuns`. A missing field renders exactly as today.
- **In development:** only `"true"` enables, and it is true only while `PROACTIVE_RUNS_ENABLED` is on.
- **Kind once finished: a feature switch.** It trades an audited, bounded recall risk for cost, which a deployment may reasonably not want. Tier 2 additionally needs a `watch_triage` Task-models assignment, and the empty assignment is its switch.

| PR | Scope | Behaviour while the flag is on |
|---|---|---|
| **T.0: measure the single-stage alternative** | No code. On dev, run the readout's forced-run recipe with a Haiku 5.5 watcher: tokens, dollars and cache reads per run, with and without the 1-hour static TTL on the tools and system point. Record it in `quiet-watcher.md` §6 | — (data for §1.2 and §7) |
| **T.1: record the probe** | `WatchProbeRecorder` and the `watch_probe` frame (headless watch runs only); `fingerprint_result` in `apis.shared`; `report.state.wakeAt` (digest pin; spec tokens re-measured and stated); the worker stores `probe`, `fingerprintVersion`, `probeRunId`, `lastFullRunAt`, `wakeAt` on `SCHEDSTATE#`; the flag plumbing; the CLAUDE.md SSE row; the tier 1 coverage property test (§6.4) over a first slice of the corpus | Runs unchanged; full runs leave a probe |
| **T.2: `watch_triage`, tier 1, in shadow** | `InvocationRequest.watch_triage` routed beside `workflow_prompt`; tool resolution through the turn's phases; the read-only re-check; concurrent replay; fingerprint compare; `watch_triage_result`; `run_watch_triage` in `apis.shared.harness`; the worker invokes triage on each watch run, records the verdict on the `SCHEDRUN#` row, and **always** runs the full run; the §2.4 and §2.5 unit tests | Same outcomes as today; every run records what tier 1 would have done |
| **Decision point** | The T.2 shadow readout: tier 1 settle rate per connector, shadow misses (must be zero), latency, measured cost | Decides whether T.3 is built (§7) |
| **T.3: tier 2, in shadow** | The `watch_triage` task (no default model); `watch_decider.py` (constant system prompt, strict `verdict` tool, digest-pinned); the `watch_triage` `callKind` in `SIDE_CALL_KINDS`; the session-row check from §4.2 | Same outcomes; changed runs record what the decider would have said |
| **T.4: the recall bar** | The full corpus (§6.2) and `watch_triage_recall.py`; a run per candidate model with its cost; the 7-day dev shadow readout (§6.5) recorded in this spec | Decides which models may be assigned, and whether T.5 ships |
| **T.5: gate on** | The worker skips the full run when triage settles quiet; a quiet triage leaves only its run row and state; the staleness floor and `wakeAt` backstops; the `WatchTriageLateFinding` metric and alarm; the run history shows "Checked, no change" (tier 1) or "Checked by the decider" (tier 2) | Quiet runs cost tier 1 or tier 2 |

### 8.1 T.1 as built

- **The fingerprint is of the tool's own result.** `WatchProbeRecorder` is registered at `HookOrder.SDK_FIRST`, so it runs before the offloader (order 70) and the MCP App note rewrite `event.result`. That is what a T.2 replay of the same call returns, so the two compare like for like.
- **The frame's calls are ordered by the stream, not the hook.** A concurrent batch finishes in any order. The worker orders the probe by the run's `tool_trace` (the order the model asked), and stores nothing when the frame and the trace name different calls.
- **No probe on a resumed or continued leg.** That leg's agent sees only part of the run's calls, and a probe must cover all of them.
- **`input` is stored as canonical JSON text**, not a map. DynamoDB refuses floats, and the 2,000-character bound is counted on that text.
- **Hidden from the state route.** The five fields are excluded from `WatchState`'s dump, so `GET /schedules/{id}/state` is unchanged.
- **A run whose probe can't be read leaves none.** The old baseline is removed rather than outliving the full run that replaced it, and `lastFullRunAt` still moves.
- **`report` spec growth, measured on dev** with `scripts/measure_tool_spec_tokens.py`'s CountTokens helper against Haiku 4.5: 364 → 416 tokens (+52), 1,303 → 1,497 characters. Haiku 5.5 refuses CountTokens.
- **The coverage corpus's first slice** has 6 prompts (one per source shape) and 39 variants, all synthetic.

### 8.2 T.2 as built

- **Where the tools come from.** The Runtime side is `apis/inference_api/chat/watch_triage.py`. It resolves the tools through the turn's own phases: `resolve_turn_agent` (with no use recorded) for an Agent watcher, then `_resolve_effective_tools`, then `_build_turn_tools`. A fresh headless session holds no files, so no attachment auto-enable or document tool applies, as on the run's first turn. An Agent the caller may no longer use, or a project harness, is `probe_refused`.
- **How the tools are loaded, with no agent.** The registry, Gateway and external MCP tools are assembled inside `BaseAgent` (`_register_external_mcp_tools`, `_build_filtered_tools`). `TurnToolSet` (`agents/main_agent/tool_set.py`) runs exactly those inherited methods and nothing else of `BaseAgent.__init__`. A Strands `ToolRegistry` then loads them as an `Agent` would (`process_tools`), and `cleanup()` releases the MCP clients. The turn path is unchanged, and a test pins every attribute those methods read, so the two can't drift.
- **How a call is replayed.** It streams the tool the way Strands' executor does and keeps the last `ToolResultEvent`, with an empty invocation state. A tool that needs the agent's `ToolContext` raises, so its probe escalates. No such tool is in `PARALLEL_SAFE_TOOLS` today. The `ExecuteToolStage` middlewares and the `Before*` hooks don't run. That matters only for a hook that rewrites a read-only call's input: `WebSearchDefaultsHook` is the one today, and it is off everywhere. Such a hook would make the replay differ from the baseline, which escalates and is never a miss.
- **An error result escalates, even when it matches.** A replay that raises, times out (10 s) or returns `status: "error"` is `probe_error`. §2.1 keeps an errored call in the probe, so one that errored in the full run escalates every time until a full run makes it succeed. That costs money, never recall.
- **The worker's own outcomes.**
  - A triage the worker couldn't invoke or read is `triage_failed`, an escalation not in §4.1's list.
  - A run §2.4 skips records `{verdict: "skipped", reason}`, with `reason` one of `held_items`, `no_probe`, `version_mismatch`, `instructions_changed`, `wake_due` or `stale` (`skip_reason`, `apis/shared/scheduled_prompts/watch_triage.py`), so the readout can count them. `held_items` and `instructions_changed` came later, with the brief and standing instructions.
  - Every row the run writes carries the map as `triage`, enums and a duration only.
- **One session id.** The worker mints the run's headless id before the triage and passes it to both the triage and the full run, so the two share a microVM (§4.1).
- **A shadow miss is logged.** A notifying full run whose triage said `quiet` logs a warning that names the schedule and the run, and no content.
- **No `decider` field yet.** T.3 adds it to `WatchTriageRequest` with the decider.
- **No `C#` row.** The triage makes no model call, so tier 1 costs Runtime compute and the probe's tool calls only.
- **`WATCH_TRIAGE_MAX_STALENESS_HOURS`** is read by the worker (default 24, kept between 1 hour and 30 days). It isn't wired through CDK, so a deployment changes it on the worker's environment.
- **The run history** gains `triage` on `ScheduleRun` and on the SPA's `ScheduleRun` type. Nothing renders it while triage runs in shadow.

### 8.3 The T.2 shadow readout

**Ran 2026-11-27 to 2026-12-07** on dev. Results are in §8.4.

Five watchers ran on the dev user's own tools. Each prompt is written so that only a real change notifies:

| Watcher | Source | Model, cadence | What it covers |
|---|---|---|---|
| account (stable) | `whoami` | Haiku 5.5, 30 min | A result that never changes |
| static page (stable) | `fetch_url_content`, a static public page | Haiku 4.5, 30 min | A stable web page, and the Haiku 4.5 cost line |
| random id (volatile) | `fetch_url_content`, a random-id endpoint | Haiku 5.5, 30 min | A result that differs on every call and is never a finding |
| clock (volatile) | `fetch_url_content`, a CDN trace page whose timestamp changes on every call | Haiku 5.5, 30 min | The same, from a timestamp |
| new commits (findings) | `fetch_url_content`, a busy public repo's newest commit | Haiku 5.5, 30 min | Real findings, so the shadow has positives to check against |

Choices made:

- **Every watcher runs at 30 minutes.** The plan was 15 for the Haiku 5.5 watchers, but a 3-hour first readout measured $0.0036–0.0070 a run, about 2.3× the estimate, so all five moved to 30 minutes on 2026-11-27 at 18:46Z. The per-run comparison doesn't depend on cadence, because both are past the 5-minute cache life.
- **No write-tool watcher.** Every write tool the dev user has would create something real on each run, so `write_tool` is counted only if a natural run makes one.
- **The estimate is about $6.5 for the week:** about $3.4 for the four Haiku 5.5 watchers and about $3 for the Haiku 4.5 one. The triage itself makes no model call.

`backend/scripts/watch_triage_readout.py` reads the rows. Its rules are in `apis/shared/scheduled_prompts/triage_readout.py`. Per watcher it reports:

- runs, outcomes, verdicts and reasons;
- the settle rate, shown as `—` under 20 triaged runs;
- the triage's p50 and p95 duration;
- shadow misses, by run id, to read by hand;
- the full runs' cost at the catalog's rates.

It prints no user, schedule or content ids.

T.1 and T.2 can ship before anyone decides on tier 2. A deployment that never assigns a `watch_triage` model gets tier 1 alone.

### 8.4 The readout, and the tier 2 decision

Read on 2026-12-07 with `watch_triage_readout.py --since 2026-11-27T00:00:00Z --label-prefix "Triage readout:"`, and again from 2026-11-29T00:11Z, after the 1h static-prefix TTL (#2561) went live. Per-run cost is the full runs' model cost at catalog rates.

| Watcher | Runs | Tier 1 settled | Reasons, other than `unchanged` / `changed_no_decider` | Shadow misses | Per run, before → after the TTL |
|---|---|---|---|---|---|
| account (stable) | 449 | 100% of 446 | `no_probe` 2, `instructions_changed` 1, `triage_failed` 1 | 0 | $0.0054 → $0.0032 |
| static page (stable, Haiku 4.5) | 446 | 100% of 443 | `no_probe` 2, `instructions_changed` 1, `probe_error` 1 | 0 | $0.0095 → $0.0061 |
| new commits (findings) | 449 | 90% of 446 | `no_probe` 2, `instructions_changed` 1 | 0 | $0.0073 → $0.0063 |
| random id (volatile) | 449 | 0% of 442 | `wake_due` 4, `no_probe` 2, `instructions_changed` 1, `probe_error` 1 | 0 | $0.0044 → $0.0030 |
| clock (volatile) | 449 | 0% of 427 | `wake_due` 19, `no_probe` 2, `instructions_changed` 1, `probe_error` 1 | 0 | $0.0059 → $0.0040 |

What it shows:

- **Recall held.** No shadow misses in 2,239 triaged runs. All 44 runs that found a new commit were escalated, exactly the notify count. The clock watcher's one notify was the full model's own false positive, and triage had escalated it.
- **Stable sources settle; volatile ones never do.** Tier 1 escalated a stable source 3 times in about 890 runs (`probe_error` and `triage_failed`). Each cost one full run and missed nothing.
- **Triage takes 2.7–3.1 s at p50** and 4.7–9.4 s at p95, with no model call.
- **The full runs cost $10.74** in all, about $1 a day, above the $6.5 estimate because the window ran ten days. Per-run cost fell 14–41% once the 1h TTL let a 30-minute watcher read its tools and system prefix.
- **Every watcher's full run errored at 2026-12-02 15:36Z and 16:06Z**, the Chief of Staff watchers too. Triage's verdicts were normal on those runs, so the cause is outside triage.
- `no_probe` 2 and `instructions_changed` 1 per watcher are the first runs and PR 4.4's `report` change (#2560). The one `paused` row each is the cadence change.

**The dev Chief of Staff watchers were never triaged.** In the same window the standing-thread watcher made 254 runs, 195 of them quiet, at $0.034 a run ($8.61), and every one was skipped as `no_probe`. The morning brief's 18 runs were skipped as `held_items` (16) and `no_probe` (2). The worker logs that a run left no probe but not why. `personal-assistants.md` §4 step 4 records that the dev watcher's source tools aren't read-only for triage, which would make every run `write_tool`; that is not yet confirmed from a trace.

**Decision: T.3 is not built for now.** Tier 2 only helps a source whose results change without a finding. On Haiku 5.5 at 30 minutes that saves about $0.06–0.07 a day per volatile watcher, and nothing for a watcher that leaves no probe, which is the case for the one real watcher that feeds a thread. The next steps are:

1. **Find out why the Chief of Staff watcher leaves no probe.** Log the frame's `reason` in the worker, then fix the cause if it is fixable (read-only annotations on its source tools, for example). This is where most of the possible saving is.
2. **T.5 for tier 1 alone, after the full §6.5 shadow.** This readout is encouraging but narrower than §6.5's bar: natural traffic only, no planted changes (so no P4 case was tested against `wakeAt` or the floor), and fetch and `whoami` sources rather than the GitHub and Drive connectors. T.5 can ship with no `watch_triage` model assigned once that shadow passes.

Revisit T.3 if watchers on volatile sources become common, or if a watcher runs a model well above Haiku 5.5's price (§7 scenario D).

## 9. Considered and rejected

### 9.1 A decider that calls the fetch tool itself

One option is to give a small model the watcher's prompt, the state, and only the connector tool it needs, and let it fetch and judge. That was rejected for three reasons:

- **It costs at least two calls.** One to choose arguments, one to read the result.
- **It carries the tool's spec** in `toolConfig`. Connector specs are a large part of today's prefix.
- **It puts the hardest step on the weakest model:** choosing arguments and cursors correctly. A wrong argument is a silent miss, because the call succeeds and shows nothing new.

Replaying the full run's own calls removes that step. It is held as a fallback only if probes turn out to be rare (scenario C dominating), and it would be measured against the same §6 bar.

### 9.2 Change detection in the worker

Rejected in §4.1: it would copy the tool path across the import boundary.

### 9.3 Stripping volatile fields from version 1

Rejected in §3.2. A per-connector guess at what is noise can hide a change. Measure first.

### 9.4 Trusting the decider's `quiet` without a floor

Rejected. With no full run on a schedule, nothing would ever check the decider again, and nothing would catch time-based findings. The one-a-day floor is both the backstop and the production audit (§6.6).

## 10. Open questions for the developer

1. **Build tier 2 at all?** *Answered 2026-12-07 (§8.4): not for now.* §7 says tier 2 adds little once the schedule model is Haiku 5.5 and the source is stable. Should T.3 wait on the T.2 decision point as planned, or is a frontier-model watcher a case you want served now?
2. **The staleness floor.** Is 24 hours the right default for `WATCH_TRIAGE_MAX_STALENESS_HOURS`? Should a user be able to shorten it per watcher ("check fully every 6 hours"), or is it a deployment setting only? Each extra full run a day is one more full run's cost (~$0.0076 on Haiku 4.5).
3. **Is zero misses the right bar?** §6.3 fails a model on one miss in ~600 trials. A deployment that wants a cheaper watcher might accept a stated miss rate. Is "zero, or not assignable" a platform rule, or a default a deployment may relax?
4. **A stable Runtime session per watcher?** Minting the run's id per run means a fresh microVM, and a cold start, for each triage. A per-watcher id (`watch-{scheduleId}`) might find a warm microVM, but would pin one watcher's runs to one VM. Should T.2 measure both?
5. **Hand the probe's results to the full run?** On escalation, the full run re-fetches what the probe just fetched. Passing the results in the full run's user message would save the fetch and a tool round, but it changes the full run's input. It would then need its own recall check against today's full run. Worth a follow-up after T.5, or never?
6. **Should a quiet triage show in the bell's 24-hour summary?** The run history counts it as a check. Does the user want to see "checked 92 times, 88 with no model" anywhere, or is that admin-only detail for `/admin/costs`?
7. **Project schedules.** Slice 1's watch mode is personal only. Does triage wait for project watchers, or should the probe's tool resolution be built project-aware from the start?
