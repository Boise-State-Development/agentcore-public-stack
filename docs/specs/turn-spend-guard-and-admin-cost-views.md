# Turn spend guard + admin cost views

> Status: DRAFT. Built: the Agents tab (§5.2) and the cost measurement (§4.7), both 2026-12-29. No ceiling exists. Written 2026-12-28 after a review of
> the AWS Agent Tokenomics Framework
> ([awslabs/agent-tokenomics-framework](https://github.com/awslabs/agent-tokenomics-framework),
> Apache-2.0, published 2026-12-07). That review found this stack ahead on
> optimization and observability and behind on one thing: **nothing stops a turn
> or a conversation on what it has spent.** This spec closes that gap and adds the
> two admin cost views we already hold the data for.

## 1. Summary

Two parts, independent of each other.

**Part A: spend guard.** Two optional dollar ceilings on a quota tier:

| Ceiling | Field | Checked | On reaching it |
|---|---|---|---|
| Per turn | `maxCostPerTurn` | Between tool rounds, inside the turn | The turn ends cleanly with a notice; history stays answered |
| Per conversation | `maxCostPerSession` | Before the turn (existing quota check) and between tool rounds | The turn ends or is refused; the user is told to start a new conversation |

Both are null by default, and null means no ceiling. A tier opts in by setting a
value, which is the rollout gate (the same choice `quota-cooldown-windows.md`
makes for `window_cost_limit`). See §9 for the flag question.

**Part B: admin cost views.**

1. A working **cost by quota tier** (`GET /admin/costs/by-tier` is a stub that
   returns `[]` today).
2. A standalone **Agents** tab on the admin Costs page (spend per Agent exists
   only inside the release comparison today, keyed by raw agent id).

## 2. Why

- Quota is checked once, before the first model call (`_check_turn_quota`,
  map stage B6). After that a turn can spend without limit until it ends.
- The only in-turn stop counts rounds, not dollars (`tool_loop_guard.py`: 200
  tool rounds, or 10 identical ones). A turn of 40 rounds over a 150k-token
  history is far more expensive than 200 rounds over a short one, and the round
  count cannot tell them apart.
- A scheduled run's `maxCostPerDay` is charged after the run, so it holds the
  next run and cannot stop the current one (`scheduled_prompts/budget.py`).
- `sessionNoticePercentage` tells a user one conversation is eating the month.
  It never blocks.
- The measured incident: Kimi K3.1 looped 316 calls in one turn at $2.19
  (2026-12-02). The round guard now catches that shape. It does not catch a
  turn that is expensive without repeating itself.

Mapping to the framework's pattern catalog, for anyone reading both: per-session
cap (TKN-11), circuit breaker and graceful stop (TKN-16), runaway detection
(TKN-19), cost attribution (TKN-17).

## 3. Non-goals

- **Token-denominated limits.** Our quotas are dollars because models differ
  widely in price. The framework's limits are tokens.
- **A per-minute chat throttle.** `quota-cooldown-windows.md` covers pacing.
- **Paths that do not run the agent loop**: api-converse, the `/v1` gateway,
  workflow prompt and checklist steps, voice, side calls. They keep their own
  checks.
- **Runtime feature toggles and judge-based model routing** from the framework.
  A toggle flipped mid-session rewrites the cached prefix, and each model has
  its own cache.
- **Stopping inside a model call.** The guard acts at tool boundaries, so the
  overshoot is at most one model call.

## 4. Part A design

### 4.1 Where it runs

A new hook, `agents/main_agent/session/hooks/turn_spend_guard.py`, a sibling of
`ToolLoopGuardHook` and built the same way.

| Event | What it does | Cost |
|---|---|---|
| `BeforeInvocationEvent` | Resets the turn's running total and reads the turn's ceilings and rates | No I/O |
| `AfterModelCallEvent` | Reads the call's usage off the assistant message (as `ContextAttributionHook` does, `stop_response.message.metadata.usage`) and adds its price to the running total | Arithmetic |
| `AfterToolsEvent` | Compares the total with the ceilings; over one, sets `event.end_turn` to the notice | One comparison |

No `BeforeModelCallEvent` hook, no awaited call, no network. The turn-path I/O
inventory (`test_turn_path_io_inventory.py`) must be unchanged by this work.

A turn that calls no tools makes one model call and never reaches
`AfterToolsEvent`. That is correct: there is nothing left to stop.

### 4.2 Where the numbers come from

Nothing new is read on the turn path. Each input is already in hand:

| Input | Source today | Change |
|---|---|---|
| The tier and its ceilings | `QuotaChecker.check_quota` resolves the tier at B6 | `TurnQuota` carries the two ceilings out |
| The conversation's cost at turn start | `session_meta.row["totalCost"]`, already read and handed to the checker | `TurnQuota` carries it out |
| The model's rates | The catalog row `_resolve_turn_model` resolved at B11 | Build the rates from that row |
| Per-call price | `CostCalculator.rates_for_call`, the one place long-context multipliers apply | Call it per model call |

**Rates, checked 2026-12-28.** The pricing snapshot is fetched today at the end
of the turn (`_get_pricing_snapshot` in `stream_coordinator.py`, one awaited
catalog lookup). The guard does not need it. `_resolve_turn_model` already
holds the catalog row (`managed_model`, from `_find_managed_model`), and
`pricing_for_model(row)` in `apis/shared/costs/pricing_config.py` builds the
same pricing dict from a row with no catalog read, long-context threshold and
multipliers included. `side_call_metering.py` already prices this way. So
`TurnModel` gains the pricing dict, built at B11, and a turn with no row gets
none and an inert guard.

**Transport, checked 2026-12-28 against Strands 1.71.0 (our pin).** The
ceilings, the starting session cost and the pricing dict travel in
`invocation_state`, never on the agent: the agent is cached by configuration
and one session can be served by more than one agent. `BeforeInvocationEvent`,
`AfterModelCallEvent` and `AfterToolsEvent` all carry `invocation_state`, and
the chat route already builds one per turn (`turn_invocation_state`, where the
unattended run is added under `RUN_STATE_KEY`). The guard's inputs go under a
key of their own beside it.

One thing to handle: `AfterModelCallEvent` also fires for a response a hook
then discards with `retry`. That call was billed, so its usage is counted.

### 4.3 How it stops

Exactly as the tool-loop guard does, and for the same reasons:

- `AfterToolsEvent.end_turn = notice`. Strands appends the tool results, then
  the notice as the final assistant message, and returns without calling the
  model again. History ends on an assistant message with every `toolUse`
  answered, so a follow-up is an ordinary turn.
- The notice is appended once at the end of history. The cached prefix is
  untouched, and the next turn reads it as an ordinary suffix.
- The stream coordinator reads the hook's `stopped` at `done`, streams the
  notice as a text message and emits a `stream_error`. Generalize
  `_tool_loop_stop` / `_tool_loop_stop_events` to take either guard's stop
  rather than adding a parallel pair.
- On the interrupt path `AfterToolsEvent` fires but Strands returns before
  reading `end_turn`. The guard can set it there and never act on it, as today.

Notice copy (platform-voiced, the model writes none of it):

- Turn: "⚠️ This response was stopped because it reached the spending limit
  for a single response ($X). Your conversation is intact. You can ask it to
  continue from here, or narrow the request."
- Conversation: "⚠️ This conversation has reached its spending limit ($X).
  Start a new conversation to continue." See §4.5 for what the user can carry
  over.

### 4.4 Contract changes

- **SSE:** a new `stream_error` code `spend_limit` (recoverable), `metadata`
  `{reason: "turn_cost" | "session_cost", spentUsd, limitUsd}`. It is a new
  value inside an existing event, not a new event. Check all three clients
  render an unknown `code` by its `message` (SPA, `tui/`, `ios/`) before
  merging; add the row to the CLAUDE.md SSE table.
- **Quota tier:** `maxCostPerTurn`, `maxCostPerSession` (Decimal, optional,
  `gt=0`) on `QuotaTier`, the admin tier form and its TypeScript interface.
- **`C#` row:** `spendStop` on the turn's last row, beside `toolLoopStop`,
  with `outcome: "error"`. Add it to `CALL_ROW_PROJECTION`.
- **Quota events:** one event per stop, so the admin event viewer lists them
  with the warnings and blocks it already shows.
- **EMF:** `TurnSpendStop` in the `PromptCache` namespace (or a new `Quota`
  one). No alarm; a stop is the guard working.

### 4.5 The conversation ceiling

Checked in two places:

1. **Before the turn**, in `check_quota`, from the session cost it already
   has. Over the ceiling, the turn is refused with the notice and nothing
   reaches the model.
2. **Inside the turn**, as starting session cost plus the turn's running total.

A refused conversation would strand the user's context. Options, for a decision
in review:

- (a) Allow one more turn after the ceiling, capped by `maxCostPerTurn`, so
  the user can ask for a summary. Simple, slightly leaky.
- (b) Refuse, and point at conversation fork (`SESSION_FORK_ENABLED`), which
  already carries context into a new conversation.
- (c) Refuse outright.

Recommendation: (b) where fork is on, (c) otherwise.

### 4.6 Edge cases

| Case | Behaviour |
|---|---|
| Model with no rates (unpriced) | Guard is inert. `UnmeteredModelCall` already alarms on this |
| Quota check failed open, or enforcement off | No ceilings arrive; guard is inert |
| Resume after an interrupt | The quota check is skipped on resume today, so no ceilings arrive. Carry the ceilings and the amount spent before the pause in `PausedTurnSnapshot`, so a turn cannot reset its total by pausing |
| `@`-mention turn on a second Agent | The hook holds only per-turn state and reads its inputs per invocation, so nothing is shared or stale |
| Unattended run (schedule, watcher) | Same guard, same tier. This is the first thing that can stop a scheduled run mid-run |
| Unlimited override | No ceilings. An override is an explicit admin decision |
| Side calls (title, tool summary, compaction) | Not counted. They are bounded and metered on their own rows |
| Stopped turn (user pressed Stop) | Unchanged; the interrupted-usage estimate handles it |

### 4.7 Choosing values

Do not guess a default. Before any tier gets a value:

1. Read the distribution of cost per chat turn and per conversation from prod
   `C#` rows (p50, p99, p99.9, max, by model). The tool-loop guard was sized
   this way: 97,312 turns, p99.99 = 49 model calls. **Done, below.**
2. Run the guard in **shadow** for one release: it computes and emits
   `TurnSpendWouldStop` with the candidate ceilings and stops nothing.
3. Set real values only where shadow shows no legitimate turn would have been
   stopped, or where an admin accepts that it would.

#### Measured on prod, 2026-10-01 to 2026-12-28

`backend/scripts/turn_cost_distribution.py` over an export of the cost rows:
130,514 turns ($8,860.53) by 2,775 users in 20,011 conversations ($9,187.01,
lifetime). The range's rows sum to $9,252.10 against $9,251.70 on the daily
rollups. 61 turns holding an unpriced call are left out.

| | p50 | p90 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|---|
| Per turn | $0.02 | $0.18 | $0.66 | $1.74 | $4.08 | $7.32 |
| Per conversation | $0.12 | $0.88 | $6.29 | $20.93 | — | $72.56 |

By model, the three that carry 95% of turn spend:

| Model | Turns | p50 | p99 | p99.9 | max | Share of spend |
|---|---|---|---|---|---|---|
| Sonnet 5 | 85,283 | $0.02 | $0.46 | $1.11 | $4.52 | 49% |
| Sonnet 5.5 | 27,510 | $0.03 | $0.53 | $1.17 | $3.13 | 24% |
| Opus 5.5 | 5,890 | $0.16 | $2.18 | $4.78 | $7.32 | 22% |

What a ceiling would have done. A turn is *stopped* only if it had a model call
still to come when it reached the ceiling; "avoided" is what came after.

| Per turn | Turns stopped | Users | Avoided | Of spend |
|---|---|---|---|---|
| $1 | 376 (0.29%) | 108 | $224.60 | 2.5% |
| $2 | 64 (0.05%) | 27 | $65.29 | 0.7% |
| $3 | 20 (0.02%) | 11 | $24.40 | 0.3% |
| $5 | 3 | 2 | $2.72 | 0.03% |

| Per conversation | Conversations | Users | Later turns refused | Spend after it | Of spend |
|---|---|---|---|---|---|
| $5 | 272 (1.4%) | 163 | 6,138 | $1,446.24 | 16% |
| $10 | 90 (0.4%) | 75 | 2,173 | $683.58 | 7% |
| $20 | 21 (0.1%) | 16 | 571 | $268.33 | 3% |
| $50 | 1 | 1 | 25 | $22.14 | 0.2% |

What it says:

- **A turn ceiling is a safety stop, not a saving.** No turn in 89 days passed
  $7.32. A $5 ceiling would have stopped three turns, all on Opus 5.5 and all
  of which went on to complete.
- **One flat number mostly hits Opus.** 51 of the 64 turns a $2 ceiling stops
  ran on it, at 4.5% of turns. Below $3 a ceiling is a model restriction in
  disguise.
- **The guard cannot reach most turns.** 85% make one model call, so there is
  nothing left to stop; the largest single call was $4.45.
- **The money is in long conversations.** The top 1% of conversations hold 27%
  of the spend. The conversation figures are an upper bound on a saving, not a
  forecast: a refused user starts a new conversation and spends again there.

Candidates for shadow (step 2): **$3 and $5 per turn, $20 and $50 per
conversation**. For scale, Opus 5.5's own per-turn p99.9 is $4.78, so $3 would
stop some of its ordinary heavy turns, and $20 sits at the conversation p99.9.

Limits of this: it replays what happened, so it can't tell a runaway turn from
a legitimate expensive one. Rows before mid-November carry no `outcome`. An
unattended run is not marked on the row and is counted as a turn. A pause that
was abandoned is joined to the next question. Prod's default became Sonnet 5.6
on 2026-12-29, so re-run the script before setting a value.

## 5. Part B design

### 5.1 Cost by quota tier

Problem: tier membership is resolved per user (direct assignment, role, email
domain, default), so grouping a month's spend by tier at read time means one
resolution per user.

Design: stamp the tier at write time. The turn already resolved it at B6, so
this costs no read.

- The per-user monthly summary row (`USER#<id>` / `PERIOD#YYYY-MM`) gains
  `tierId`, set by the same `update_user_cost_summary` write that adds the
  turn's cost. A turn with no resolved tier (resume, continuation, fail-open)
  leaves the attribute alone.
- `GET /admin/costs/by-tier?period=` becomes one query on the existing
  period GSI, grouped by `tierId`: users, cost, cost per user, share of the
  total, and how many users are over 80% of their limit.
- Stated limit: a user whose tier changes mid-month has the whole month
  attributed to the latest tier. Rows written before this ships have no
  `tierId` and group under "Unknown"; nothing is backfilled.

SPA: a "Tiers" tab on the admin Costs page, one row per tier, linking to the
tier in Quota Tiers.

### 5.2 Agents tab

Built 2026-12-29. A top-level "Agents" tab on the admin Costs page, before
Releases, on the month selector the other tabs use, with no baseline/candidate
pair. It reads `LEDGER#AGENT`, so it needs `RELEASE_LEDGER_ENABLED` and
`features.releaseLedger`; with them off the tab is not offered and the route
404s (auth first). It has no flag of its own.

`GET /admin/costs/agents?period=YYYY-MM&limit=100`, scope `admin.costs`
(`app_api/admin/costs/agent_spend_routes.py`, table in `agent_spend.py`). It is
not one of the `/costs/ledger` routes because those carry ids and numbers only
(release-ledger D7), and this one returns Agent and owner names. The names
include private Agents': an admin with `admin.costs` can already see each user's
spend by email on the same page.

- **Columns:** Agent (owner under it), turns, cost, cost per turn, waste, waste
  per turn, tool error rate, share of the month's cost. The per-turn figures are
  `ledger_kpis.group_kpis`'s, so a tool error rate under 20 calls is "—".
- **The rows add up to the ledger's total for the month.** Grouped rows make that
  true, and stay under the Agents whatever the sort:
  - *Smaller Agents*: everything past the `limit` largest that still exist.
  - *Deleted Agents*: one row, with no ids. One row each took 86 of the 100
    places on dev and pushed Agents that still exist out of the list. A deleted
    project's harness is in it too, since its record is gone.
  - *Projects and personal assistants*: hidden Agents (`is_hidden_agent`),
    counted but never named and sent without ids. The label says what the row
    holds; "System agents" would have read as ours rather than the users'.
  - *No Agent*: the `LEDGER#VERSION` counters less every Agent's. It holds
    API-key, voice and side calls too, so it gives no cost or waste per turn. It does give its
    waste in dollars, as every row does: on dev most of a month's waste was here.
- **Waste** is the ledger's `wastedUsd`, which includes expected re-writes (a
  model or Agent switch), and the tab says so. The Agent rows don't carry the
  subsets that would split those out.
- **Names unreadable:** the rows show ids and the tab says so. Nothing is then
  called deleted, and hidden Agents cannot be grouped, so they show as ids.
- **Opening a row** shows its daily cost and turns. The days travel with the
  row, so grouped rows open too and no second request is made.

The total is model usage recorded by the ledger, so it starts when the ledger
(or its backfill) does, and it can differ from the page's Total Cost card, which
adds platform cost where that sync is on.

### 5.3 Later, not in this spec

- **A per-Agent ceiling** set by the Agent's owner or an admin (the framework's
  per-agent caps, TKN-07 to TKN-10). It fits the same guard, as a third value
  in `invocation_state`, and waits on §4.7's data.
- **An admin cost advisor**: the `efficiency-review` skill's reading of the
  ledger and `diagnoses.py`, as an admin-only Agent.
- **Usage events on EventBridge**, which would let the framework's control
  plane read this stack's data.

## 6. Cost, cache and latency

| Question (CLAUDE.md tenet) | Answer |
|---|---|
| What does this add to the prompt, every turn? | Nothing. No system prompt, `toolConfig` or history change on a turn that is not stopped |
| On a stopped turn? | One short notice appended at the end of history, once |
| Latency before the first token? | None: no `BeforeModelCallEvent` hook, no awaited call. The I/O inventory must not change |
| New reads or writes on the turn path? | No reads. One attribute on an existing write (§5.1). One quota event per stop |
| New AWS resources? | None |

## 7. Tests and proof

- Unit: accumulation across calls, long-context multiplier applied per call,
  stop at each ceiling, inert with no ceilings or no rates, per-turn reset.
- History ends on an assistant message with every `toolUse` answered after a
  stop (the tool-loop guard's test, parameterized).
- Prefix hashes (`toolConfigHash`, `systemPromptHash`, `historyHash`) show no
  re-write between the stopped turn and the next.
- Interrupt path: `end_turn` set on a pausing batch does nothing; the resumed
  turn keeps the amount spent before the pause.
- `test_turn_path_io_inventory.py` unchanged without `UPDATE_TURN_IO_INVENTORY`.
- Two users on one session id never share a running total.
- Smoke matrix: one row with a low ceiling that asserts the frame order
  (`tool_result`s, notice, `stream_error: spend_limit`, `metadata`, `done`).
- Dev: a tier with `maxCostPerTurn` of a few cents, a multi-tool turn, then a
  follow-up that continues.

## 8. PR plan

| PR | Content | Behaviour change |
|---|---|---|
| 1 | Script: turn and conversation cost distribution from `C#` rows; record the numbers in §4.7 (built) | None |
| 2 | Tier fields, `TurnQuota` plumbing, the hook in shadow (`TurnSpendWouldStop`) | None |
| 3 | Enforce the turn ceiling: stop, `spend_limit`, `spendStop`, quota event, three clients, CLAUDE.md row | Only for a tier with a value |
| 4 | Conversation ceiling, pre-turn and in-turn, with the §4.5 decision | Only for a tier with a value |
| 5 | `tierId` on the monthly row, `/by-tier`, Tiers tab | Admin UI |
| 6 | Agents tab (built) | Admin UI |

PRs 5 and 6 do not depend on 1 to 4.

## 9. Open questions

1. **Flag or no flag?** Null ceilings make the guard inert, and the cooldown
   spec gates the same way. The feature-flag rules allow that for a change
   gated by something a deployment already chose. The case for a flag is that
   Part A lands over three PRs. Recommendation: no flag; shadow first.
2. §4.5: (a), (b) or (c) for a conversation at its ceiling?
3. ~~§5.2: one row for hidden Agents?~~ Built as one row, "Projects and personal
   assistants".
4. Should a stop count toward `outcome` quality KPIs on the release ledger, or
   be split out as the deliberate re-writes are?

## 10. Found while writing this, not part of it

- **Daily quota tiers never enforced.** `QuotaChecker._get_current_period`
  read `PERIOD#YYYY-MM-DD` for a daily tier, and the only writer of that
  summary (`sessions/metadata.py`) keys by `YYYY-MM`, so the check always saw
  $0. Reproduced with a test over real storage and filed as #2947. The fix
  removes the daily period: every tier is monthly, and a tier stored as daily
  is read as monthly. The ceilings in this spec therefore sit beside one
  period, the UTC month.
- The framework's quota hook fails closed on a store error; ours fails open.
  That is a deliberate choice here and this spec does not change it.
