# Quiet Watcher — Slice 1 of the Proactive Agent Gaps

**Status:** PR 1.1, PR 1.2 and PR 1.3 built (see §5); dev readout in §6. On in the `development` GitHub environment and `environment.development.ts` since 2026-11-25; off by default and in prod.
**Date:** 2026-11-25
**Targets branch:** `develop`
**Parent:** `docs/specs/proactive-agent-gaps.md` (slice 1: G1 job state, G2 silent outcome, G3 step 1 polling, G4 `agent_item`)
**Flag:** `PROACTIVE_RUNS_ENABLED` / `CDK_PROACTIVE_RUNS_ENABLED`, `features.proactiveRuns`. In development: off by default, only `"true"` enables.
**Companion:** `docs/specs/quiet-watcher-triage.md`, the design for the second triage stage (a decider that settles whether a watch run has anything new before the schedule's own model runs).

---

## 1. What a user gets

A schedule can be a **watcher**. "Every 15 minutes, check my GitHub notifications and tell me when something needs me." Every run checks. A run that finds nothing new leaves **nothing behind**: no conversation, no unread dot, no notification. A run that finds something new leaves one conversation and one bell item per finding. The schedule's page shows every run, quiet ones included, and what the watcher is tracking.

## 2. Decisions (2026-11-25)

| Question | Decision | Why |
|---|---|---|
| Is a watcher a new entity? | **No: a schedule with extra fields** (`mode`, `modelId`) and a state item beside it | Reuses the form, dispatcher, worker, pauses and slice 0's notices. A new entity can come with push triggers (slice 5) |
| How is a quiet run kept cheap? | **One run on the schedule's own model**; the form steers intervals under 1 hour to a small model | A run must call connector tools to see what's new, so triage can't be a toolless side call. Measure quiet-run cost on dev before adding a second stage |
| Where does a finding show up? | **A new conversation per notifying run**, as scheduled runs do today, plus one bell item per finding | No change to history or caching. A per-watcher feed can come later |

## 3. Design

### 3.1 Schedule fields

`ScheduledPrompt` gains:

- `mode: "standard" | "watch"`, default `"standard"`. A standard schedule behaves exactly as today.
- `modelId: Optional[str]`: the model the run uses, passed to `run_agent_headless(model_id=…)`. It is checked with `grants_model_access` at create and edit, like an Agent's model override, and is unset by default (the Agent's or the user's default, as today).

Both can be set only while the flag is on. A `watch` schedule whose interval is under 60 minutes gets a form note, not a refusal: it states the runs per day and recommends a small model. The catalog has no "small" marker, so the note doesn't guess which models are small.

**Run window (`activeHours`).** Any personal `interval` schedule, watcher or not, may carry `activeHours: {start: "HH:MM", end: "HH:MM"}`, read in its own `timezone`: `start` inclusive, `end` exclusive, an `end` before `start` crossing midnight, and `start == end` refused. Quiet hours hold a run's pushes; a run window stops the run, so the closed hours cost nothing. It is not a flag and needs none: an additive field whose absence computes exactly what it did before (pinned by a test), gated by whatever gates schedules, and nothing of it reaches the prompt, `toolConfig` or the turn path. The math is one pure module, `apis/shared/scheduled_prompts/active_hours.py`, called through `compute_next_run_at(active_hours=…)` / `next_run_for(schedule)` by create, edit, resume, the project re-arm and the dispatcher.

- **Cadence.** Interval only. Create or `PATCH` with a window on a daily, weekday or weekly cadence is a 422 (they already name their hour, so a window could only be ignored or contradict it); a switch away from `interval` removes it. `PATCH` with `activeHours: null` clears it; leaving it out keeps it, so a client that doesn't know the field round-trips it.
- **Next run.** `from + interval`, and if that falls outside the window, the window's next opening. DST follows the wall clock: an opening inside the spring-forward gap lands on the first time after it (02:30 → 03:30), and one in the repeated fall-back hour on its first occurrence.
- **Dispatcher guard 2c.** A due tick with the window closed (a late tick, a budget hold that ended at midnight) re-arms to the next opening with the conditional `rearm_schedule`, counts `HeldWindow`, and writes nothing else: no worker invoke, no `runsToday`, no `SCHEDRUN#` row, no pause. A deferred run never reads as skipped, starved or failed. Like guard 2b it always re-arms, so a closed schedule leaves the due index's head and never starves the sweep. It holds whatever `PROACTIVE_RUNS_ENABLED` says.
- **Runaway guard.** Unchanged: it counts runs in a UTC day, and a window only removes runs. `runaway_ceiling` still allows the whole-day count.
- **Daily budget** (`proactive-trust.md` §4.2). A hold still ends at local midnight in `budgetHoldUntil`, so the streak reads as before, but `nextRunAt`, guard 2b's re-arm and the bell row's `resumesAt` move to the window's opening after it (`respect_hold`, `apply_budget`).
- **Triage's `wakeAt`** (`quiet-watcher-triage.md` §2.4). `wakeAt` never moves `nextRunAt`; it only forces the next run to be full. A `wakeAt` inside the closed hours therefore waits for the opening, whose run is the first with `now ≥ wakeAt` and runs in full. That is the intent: a reminder due at 3 a.m. reaches the user when they are up.
- **Clients.** The web form offers *Only run between* under a custom interval (with the timezone, which an interval otherwise hides), and the summary reads "Every 30 minutes, 7:00 AM–10:00 PM"; the cost projection and the runs-a-day note count only the open hours. The iOS form offers the same toggle with two time pickers, and its `PATCH` sends the window only when it changed. A project schedule's form does not offer it yet; its routes leave the field untouched.

### 3.2 Watcher state (G1)

One item per watcher, beside the schedule in sessions-metadata:

```
PK = USER#{userId}   SK = SCHEDSTATE#{scheduleId}
cursors:  {name: value}   ≤ 20 entries, value ≤ 200 chars   written by the model, through report
tracking: [text]          ≤ 20 entries, ≤ 200 chars each    written by the model, through report
seen:     [key]           ≤ 500, newest last                 maintained by the worker
version:  int                                                 conditional write, so two runs never both advance it
lastRunAt, updatedAt
```

The model never writes state directly. It returns the new state through `report` (§3.3), and the **worker** writes it after the run, with one conditional `UpdateItem`. So the Runtime needs no new table access and no new tools beyond `report`, and a run that crashes writes nothing.

Deleting the schedule deletes its state. "Start over" (`DELETE /schedules/{id}/state`) clears it, so the next run reads everything as new.

### 3.3 The run (G2)

**Request.** `InvocationRequest` gains `run_mode: Optional[Literal["watch"]]`. The worker sends it for a `watch` schedule, along with `incognito: true`, so quiet runs never feed long-term memory.

**The `report` tool.** A constant injected tool, built only when `run_mode == "watch"`, the session is headless, and the Runtime's copy of the flag is on:

```
report(outcome: "nothing_new" | "notify",
       items?: [{key, title, summary?, urgency?: "now" | "today" | "fyi"}],   ≤ 10 items
       state?: {cursors?, tracking?})
```

- `key` is the finding's stable identity (a message id, an issue URL). `title` is at most 120 characters; `summary` at most 300.
- It returns `Recorded.` and does nothing else. The arguments reach the worker on the SSE stream (`tool_use` input), captured by the harness accumulator. The last call wins.
- Its spec is constant per deployment. It is pinned by a digest test, and its tokens are measured with `scripts/measure_tool_spec_tokens.py`. It is appended after every existing family in `_build_turn_tools`, so no other spec moves.
- It is **not** in `KEY_DESCRIBED_INJECTED_TOOL_IDS`. Every headless run is a fresh session, so the agent cache never hits anyway.

**The prompt.** The worker puts a bounded `<watch_state>` block in the user message:

- when this run started, in the schedule's time zone, with the weekday and the zone's name (added after the first chief-of-staff dry run, where a brief's model had no clock and guessed the day; `hold-for-brief-and-daily-limit.md` §5);
- the last run's time;
- the cursors and tracking list;
- the 50 most recent seen keys;
- one paragraph of instruction: check from the cursors, report only what's new, call `report` once at the end, and what each urgency does (`now` interrupts, `today` notifies outside quiet hours, `fyi` waits in the inbox).

After it come the schedule's `<standing_instructions>` when it has some (`proactive-trust.md` §3.1), and, for a schedule with `includeHeld` (a morning brief, `hold-for-brief-and-daily-limit.md` §3.3), a `<held_items>` block: the owner's unread `agent_item` rows from other runs since the brief's last notifying run (at most 20, display fields only, escaped like the rest), and how many runs wait on the user's answer. A brief that notifies marks those rows read. A schedule that posts into a standing thread (`postToThread`, `chief-of-staff-thread.md` §8.1) also gets a `<thread>` block last, holding the thread's notes, its recent lines and how to write the post. Each block is absent when it has nothing to show, and the SPA and the iOS app strip them all from the run's user bubble.

None of it goes in the system prompt, so the system prompt and `toolConfig` stay constant across a watcher's runs.

**Outcome rules, applied by the worker:**

| Run ended with | Worker does |
|---|---|
| `report(nothing_new)` | Quiet |
| `report(notify, items)`, every key already in `seen` | Quiet. The worker dedupes; the model's word isn't trusted |
| `report(notify, items)` with new keys | Notify, for the new items only |
| No `report`, but final assistant text | Notify, with one item titled with the schedule's label. A finding is never swallowed |
| No `report`, no text | Quiet |
| `error`, `timeout`, `oauth_required` | As today: failure streak, pause, slice 0 notice |
| Completed, but over quota (`quota_exceeded`) | A failure, never a finding: the text is the quota message. Failure streak, then the slice 0 notice |

- **Quiet** means the run's session is **soft-deleted**: moved to `S#DELETED#`, its `C#` cost rows kept for quota, the ledger and audit. No unread dot, no inbox row, and `lastRunSessionId` is left unchanged. The run's messages stay in AgentCore Memory until its retention expires (app-api's memory cascade is not run for a quiet run); the run is incognito, so nothing reaches long-term memory. The soft delete moves from `SessionService.delete_session` (app-api) into `apis.shared.sessions` (`apis/shared/sessions/soft_delete.py`) so the worker can call it, and app-api keeps calling the same function.
- **Notify** keeps the session, sets the unread dot, and writes one `agent_item` inbox row per new item: `{scheduleId, runId, sessionId, label, title, urgency, key}`. The title is the model's short display line for the user's own inbox, held to the same standard as a conversation title. No summary text goes in the inbox.
- **Either way**, the state is saved: the new cursors and tracking from `report`, plus the items' keys appended to `seen`.

**Resume.** Superseded: a resume now rebuilds every injected family from the snapshot, and `report` from the snapshot's `run_mode`, so a resumed watch run keeps `report` and its paused `toolConfig` (`_build_resume_tools`, `answer-from-inbox.md` §3.7).

### 3.4 Run history

The worker writes one row per run for **every personal schedule**, standard or watch:

```
PK = USER#{userId}   SK = SCHEDRUN#{scheduleId}#{finishedAt}#{runId}   ttl = 30 days
runId, status (completed | quiet | notify | error | timeout | paused), itemCount, sessionId?, finishedAt,
inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens
```

The counts are the whole run, every model call summed. The harness sums the per-call `metadata` frames, because the turn's `metadata_summary` never leaves the Runtime and the final frame repeats the last call. `cacheWriteTokens` was added after the dev readout: on a short run it is most of the cost, so a row without it reads cheap.

`GET /schedules/{id}/runs` returns the newest 50, behind the flag. Dollar cost per run is left for later: the run's `C#` rows land asynchronously from the Runtime, and tokens are enough to tell a 2k-token quiet run from a 40k-token one.

### 3.5 Bell

`agent_item` reads "*{label}*: *{title}*" and opens the run's conversation. Urgency only orders and badges it in slice 1. Push comes in slice 3.

## 4. Latency, cost and cache

- **The interactive turn path is unchanged.** `run_mode` is absent on every non-headless request, `report` is never built there, and nothing new is awaited before the first token. The `test_turn_path_io_inventory` stays as is.
- **A quiet run costs one small-model turn plus its tool calls.** The dev readout states the measured tokens and dollars per quiet run, and the per-day figure for a 15-minute watcher, before the flag goes on anywhere else.
- **Prefix stability across a watcher's runs.** The system prompt and `toolConfig` are constant; the `<watch_state>` block lives in the user message. The dev readout checks `systemPromptHash` and `toolConfigHash` on consecutive runs' `C#` rows. A 15-minute interval is past the default 5-minute cache TTL, so a watcher whose next run lands inside the hour asks for a 1h TTL on its tools and system cachePoints and reads that prefix across runs (§6.2).

## 5. PRs

| PR | Scope | Behaviour while the flag is on |
|---|---|---|
| **1.1: data, flag, API** | Flag plumbing (`feature_flags.py`, `config.ts`, `platform.yml`; app-api and the scheduled-runs Lambdas now, the Runtime in 1.2); `mode` and `modelId` on schedules (validated, accepted only while on); the worker passes `model_id`; the `SCHEDSTATE#` store and the `SCHEDRUN#` rows; `GET /schedules/{id}/runs`, `GET`/`DELETE /schedules/{id}/state`; this spec | A watch schedule runs like a standard one; every personal run leaves a history row |
| **1.2: the watch run** | `run_mode` on `InvocationRequest`, the `report` tool (digest pin, token measurement), harness capture of `report` input and `incognito`, the worker's state block, dedupe and outcomes, soft delete moved to `apis.shared`, the `agent_item` inbox kind; the Runtime's copy of the flag (written only while on) | Watchers are quiet until something is new |
| **1.3: the web app** | `features.proactiveRuns`; mode and model in the form, with the short-interval guidance; a schedule detail view with run history (quiet runs counted) and the state with Start over; `agent_item` in the bell | Users can make and inspect watchers |
| **Dev readout** | A 15-minute watcher on a dev connector for a day: quiet-run tokens and cost, prefix hashes, false-positive and missed findings | Decides whether a second triage stage is needed before slice 4 |

**Built:** PR 1.2, 2026-11-25. Two choices the table above leaves open: a watch run's agent is never cached (`report` is not a cache-key element, and a later turn in a notifying run's conversation must not be served it), and a run with no `report` keeps the previous cursors and tracking and adds no `run:` key to `seen`.

## 6. Dev readout (2026-11-25)

The flag was turned on in the `development` environment (#2449). A Haiku 4.5 watcher on a 15-minute interval was forced through two runs 35 seconds apart. Its prompt reports one item keyed by the day, so the first run notifies and the second is quiet.

**Passed:**
- **Outcomes:** run 1 notified, run 2 was quiet. The quiet run's conversation was soft-deleted with its `C#` rows kept. The bell item opened the notifying run's conversation.
- **Prerequisite:** a real run needs the user's scheduled-runs grant, from Enable scheduled runs on `/schedules`. Without it, the first run paused with `reauth_required`, and that pause reached the bell.
- **`report` spec:** 364 tokens beside an existing tool, by CountTokens.

**Cost per run:** about **$0.0076** on Haiku 4.5, either outcome, over two model calls.

| Call | Cost | What it does |
|---|---|---|
| 1 | $0.0068 | Writes the whole ~4.3k-token prefix to the cache |
| 2 | $0.0008 | Reads that prefix back after `report` |

A 15-minute watcher is therefore about **$0.73 a day**. The cost is the same whether the run notifies or is quiet.

**Why the prefix never caches across runs.** Run 2 read nothing, even though its `systemPromptHash` and `toolConfigHash` matched run 1's. A direct probe on the `us.*` Haiku 4.5 profile found Bedrock ignores a cache point below **4,096 tokens** of cumulative prefix:
- Prefixes of 4,076 tokens and under missed on every pair. Prefixes of 4,116 and over hit on every pair.
- A watch run's tools plus system prompt are about 3.8–3.9k tokens, so the tools and system points are dropped. Only the message point caches, and the message changes every run.
- The 1-hour static TTL doesn't help, because the minimum applies whatever the TTL.
- Padding the prompt is not an option.

So the honest baseline is a full prefix write per run. Anything that makes a quiet run cheaper has to make it smaller or skip the model. That is the second triage stage the table in §5 leaves open: a decider (plain change detection, or a small model with a short prompt) that calls the schedule's model only when something may be new. Its acceptance bar is recall on real watch prompts, because a missed finding is the failure a watcher must not have.

**Fixed after the readout:**
- **Run usage:** run rows recorded only the last call's usage; they now record the whole run.
- **Side calls:** a watch run no longer makes the Nova title and tool-summary side calls.
- **Raw block:** the user bubble no longer shows the `<watch_state>` block.
- **Summary:** the 24-hour summary no longer counts a run that never started.
- **Stale error:** a completed run clears `lastError`.

### 6.1 T.0: a Haiku 5.5 watcher (2026-11-26)

`quiet-watcher-triage.md` §8 asks for this before any triage is built: what the cheapest single-stage watcher costs. The same test watcher, on `us.anthropic.claude-haiku-5-5` ($0.11 / $0.55 per MTok), was created from the form and forced through three runs with the §6 recipe. Run 2 came 40 seconds after run 1, and run 3 came 7 minutes after run 2. Dev runs with no 1-hour static TTL (`AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL` unset on the Runtime).

| Run | Outcome | Gap | Tokens (in · out · cache write · cache read) | Cost |
|---|---|---|---|---|
| 1 | notify | — | 6 · 379 · 5,873 · 5,529 | $0.00108 |
| 2 | quiet | 40 s | 6 · 403 · 696 · 10,803 | $0.00044 |
| 3 | quiet | 7 min | 6 · 603 · 6,055 · 5,568 | $0.00123 |

Every call had the same `systemPromptHash` and `toolConfigHash`.

**What it shows:**
- **About 7× cheaper than Haiku 4.5 on today's path.** A run that writes the prefix costs about $0.0011–0.0012, against $0.0076. A 15-minute watcher is about **$0.11 a day**, against $0.73.
- **Haiku 5.5's tools and system point does cache.** That segment is 5,235–5,568 tokens on Haiku 5.5's tokenizer, which clears the minimum Haiku 4.5's 3.9k missed. Run 2's first call read 5,235 tokens from run 1. A run that reads the prefix costs **$0.00044**.
- **Cache expiry decides the cost.** With the 5-minute default, a 15-minute watcher always arrives after expiry, as run 3 did, and pays the full write every run.
- **Output is a bigger share.** Haiku 5.5 wrote 379–603 output tokens a run, against Haiku 4.5's 197. That is about a quarter of a cold run's cost and half of a warm run's.

**The 1-hour TTL, probed directly.** `scripts/probe_static_prefix_ttl.py --model-id us.anthropic.claude-haiku-5-5 --base-rate 0.11 --gap-seconds 420` sends its own ~9k-token static prefix twice, 7 minutes apart:

| Arm | Second call: read · write | Pair cost |
|---|---|---|
| 5m (today) | 1,484 · 7,500 | $0.002284 |
| 1h | 8,902 · 82 | $0.002093 |

So Bedrock honours a 1-hour point on Haiku 5.5, and one return within the hour already covers the 2× write premium. The 1,484-token read on the 5m arm's second call is unexplained; it doesn't change the result.

**What 1-hour would mean for a watcher.** A read refreshes a cached entry, so on a 15-minute cadence only the first run of a stretch writes the prefix. Every later run would cost about run 2's $0.00044, roughly **$0.04 a day**. That is an estimate from these figures. The real path wasn't run with 1-hour TTL, because the setting is one Runtime-wide variable, which changes every turn's economics, not only a watcher's (`compaction-model-relative-thresholds.md` §3.6).

**Cost of this check:** six watcher calls, $0.0028 in all, plus four probe calls, $0.0044 by the probe's own pricing. About **$0.007** on Haiku 5.5.

### 6.2 A 1-hour static prefix for short-interval watchers (2026-11-30)

**The problem, measured.** The dev "Chief of Staff: watcher" runs every 30 minutes on Haiku 5.5. Its 18 runs from 2026-11-30 18:50 to 2026-12-01 04:10 UTC cost **$0.183**, or **$0.0102 a run**. Every run's first call was a `first_write` of about 32k tokens. On 17 of the 18 runs, `systemPromptHash` and `toolConfigHash` were identical. Those first-call cache writes came to **$0.0765, 42% of the watcher's spend**. Runs land 30–35 minutes apart (the dispatcher fires on the first 5-minute tick after the interval), so the 5-minute entry has always expired. The watcher runs at about $0.43–0.51 a day against its $0.50 budget.

**The probe, every curated Claude model.** `scripts/probe_static_prefix_ttl.py --gap-seconds 420`, dev-ai us-west-2, 2026-11-30, catalog base rates. The marker now sits in the first tool, so the two arms share no cache entry.

| Model | 5m second call: read · write | 1h second call: read · write | Pair 5m → 1h |
|---|---|---|---|
| Haiku 5.5 | 0 · 8,998 | 8,916 · 82 | $0.00248 → $0.00210 |
| Haiku 4.5 | 0 · 6,263 | 5,936 · 327 | $0.01723 → $0.01516 |
| Sonnet 5.5 | 0 · 8,998 | 8,916 · 82 | $0.04951 → $0.04095 |
| Sonnet 4.6 | 0 · 6,264 | 5,937 · 327 | $0.05170 → $0.04548 |
| Opus 5.5 | 0 · 8,998 | 8,916 · 82 | $0.09901 → $0.08190 |
| Opus 4.7 | 0 · 9,388 | 8,946 · 442 | $0.12915 → $0.11312 |

`global.anthropic.claude-sonnet-5` was not run, because dev's SCP denies every `global.*` profile. Every model reachable here honours `ttl: "1h"`. The earlier note that Claude on Bedrock had no 1-hour option was wrong. The 1,484-token read that §6.1 couldn't explain came from the two arms sharing the tools segment. So a cachePoint without a ttl reads an entry a 1h point wrote: the TTL is not part of the lookup. The probes cost about $0.65 in all.

**The cost model.** Writing the prefix costs 1.25× base with the 5-minute TTL and 2× base with the 1-hour TTL. A read costs 0.1× base (0.05× on Opus 5.5 and Sonnet 5.5) and refreshes the entry's TTL. The prefix here is P = 32.7k tokens on Haiku 5.5 at $0.11/MTok: a 5-minute write costs $0.00450, a 1-hour write $0.00719, and a read $0.00036.

| Cadence | Today (5m) | With 1h | Verdict |
|---|---|---|---|
| Every 30 min (~47 runs a day) | 47 writes = $0.211 a day | 1 write + 46 reads ≈ $0.024 a day | **−$0.19 a day**, about 40% of this watcher's spend |
| Daily brief at 7 AM | 1 write = $0.0045 | 1 write = $0.0072 | +$0.0027 a day: keep 5m |
| Every 4 hours | 6 writes = $0.027 | 6 writes = $0.043 | +$0.016 a day: keep 5m |

In general, the 1h TTL adds 0.75× base to every static write and saves 1.15× base on every return between 5 and 60 minutes later. It pays once those returns outnumber the writes about 0.65 to 1. A watcher whose runs land inside the hour writes once a stretch, so it pays from its second run. A watcher whose runs land more than an hour apart never reads the entry, so it only pays the premium.

**What shipped.** The worker sends `static_prefix_ttl: "1h"` for a watch schedule whose `interval` is 50 minutes or less (`watch_static_prefix_ttl`). At 50 minutes, the 5-minute tick still lands the next run within 55 minutes. The Runtime honours the field only on a watch run (`_watch_static_prefix_ttl`). `ModelConfig.static_prefix_ttl` then gives that agent the same shape as the deployment-wide experiment arm, `AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL` (`compaction-model-relative-thresholds.md` §3.6): tools (1h), then system (1h), then messages (5m). The request bytes are pinned by the `haiku55-watch-1h-static-prefix` golden case, and every existing golden case is byte-identical.

Every other agent sends exactly the bytes it did before: interactive turns, standard schedules, daily and hourly watchers, and resumes.

- **Agent cache.** A watch run's agent is never cached, because `report` is not key-described. The TTL is still folded into the caching element of the key when it is set, so this holds by construction.
- **Resumes.** A resume rebuilds without the TTL. Since the TTL is not part of the lookup, the resume still reads a live 1h entry.
- **Cost rows.** These bill honestly through the existing path. `long_ttl_static_prefix()` reads the agent's own TTL, so a static write is priced at 2× base and the row carries `staticPrefixTtl: "1h"`.

No flag of its own. The change sits wholly inside watch runs, which `PROACTIVE_RUNS_ENABLED` already gates, and it is meant to be invisible. It adds nothing before the first token: the routes helper is a field compare plus `_is_watch_run`, with no IO. It adds nothing to the Runtime's environment.

**Dev readout after deploy.** Run the same 18-run window shape over the watcher's next day of `C#` rows. Expect one `first_write` of ~32k per stretch, then first calls that read ~32k and write only the user message, at about $0.006 a run.

**How `cacheStatus` reads it.** The classifier (`classify_cache_status`, `_derive_cache_observability`) needs no change for this, though `cache_ttl_seconds_for` still answers 300 seconds for Bedrock:

- **Run boundaries.** Every watch run is its own headless session, and the classifier only looks for a predecessor in the same session. A run's first call has none, so it is `hit` when it reads the 1h entry and `first_write` when the entry has lapsed.
- **Inside a run.** Calls are seconds apart, so the 5-minute window is the right one.
- **Reads.** A read is `hit` whatever the gap. The TTL only decides `miss_ttl_expired` against `miss_avoidable` for a write.
- **The one gap.** A call more than 5 minutes after its predecessor in the same session that re-writes a 1h static prefix would read `miss_ttl_expired` rather than `miss_avoidable`. That under-reports and never invents waste, the trade-off #753 chose, and it applies equally to the deployment-wide arm. Classifying it exactly would mean splitting a call's write into its static and message segments, which no row records.
