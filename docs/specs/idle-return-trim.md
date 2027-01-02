# Idle-return trim: build plan

**Status:** steps 1 and 2 built (2027-01-01), step 2 behind `IDLE_RETURN_TRIM_ENABLED`, off everywhere. Steps 3 to 6 not started. Written against `develop` @ `1b2eda523`.
**Design and evidence:** [`docs/one-pagers/idle-return-policy.md`](../one-pagers/idle-return-policy.md).
**Builds on:** `compaction-model-relative-thresholds.md` (the parent spec), `compaction-threshold-settings.md` (levels).

## 1. What we are building

When someone pauses for more than five minutes, the provider's prompt cache expires and the next message pays
to write the whole conversation again. Today a conversation on a 1M-window model is summarized only past
100,000 tokens, so most returns re-send everything.

Two parts:

- **Lookup.** Every summary names a stored copy of the turns it replaced. The model searches it with
  `retrieve_offloaded_content`, a tool it already has.
- **Trim.** On wide-window models, the summary is prepared from about 40,000 tokens instead of 100,000, and
  applied under today's rules: when the cache has expired, when the model or Agent changed, or at the hard ceiling.

Sonnet comes first. Opus is untested, and Haiku 5.5 gains nothing (already cut at 50,000).

## 2. Decide first: the `sooner` level already gets most of this

`sooner` (trigger 50,000, on dev behind `COMPACTION_SETTINGS_ENABLED`) needs no new trigger code. A replay through
the production compaction code, at Sonnet 5.6 rates on a 1M window, gives this input cost against `standard`:

| Pauses | Turns | `sooner` | Trim 40K → 20K, re-decided every 20K | Trim 40K → 12.5K, re-decided every 10K |
|---|---:|---:|---:|---:|
| Before every turn | 30 | −39% | −30% | **−47%** |
| | 60 | −41% | −32% | **−49%** |
| Every 5th turn | 30 | −32% | −27% | **−43%** |
| | 60 | −34% | −27% | **−44%** |
| Every 12th turn | 30 | −20% | −22% | **−36%** |
| | 60 | −24% | −23% | **−38%** |
| Never | 30 | **+14%** | 0% | 0% |
| | 60 | −18% | −14% | **−20%** |

Five synthetic conversations per length, one model call per turn, a 15,000-token system + tools prefix, no output,
summary or lookup cost. The script was a one-off and is not in the repo; step 4 adds it. Three things follow:

- **The trim's own gain over `sooner` is real but smaller than its gain over today:** 2% to 19% cheaper in
  these rows, and it never cost a conversation without pauses extra.
- **The floor matters more than the trigger.** Cutting to 20,000, which is what the recall test used, loses to
  `sooner` in most rows. Cutting to 12,500 wins. Recall at 12,500 **with the lookup** has not been tested.
- **A parked cut must be re-decided as the conversation grows.** Decided once and left, it cost 14% *more* than
  today on 60 turns with a pause every 12th.

**Recommendation:** build steps 1 to 3 whatever happens, because they make every summary safer. Then let step 4's
numbers decide between building the trim (step 5) and making `sooner` the default.

## 3. What the code says about the open questions

| Question | Answer | Consequence |
|---|---|---|
| Does deleting a conversation remove `compaction-offload/`? | **No.** `SessionDeleteCascade` has six steps and none touches it. Offloaded tool results already outlive a deleted conversation, until the 90-day S3 expiry | Fix first (step 1). app-api already has list and delete rights on the bucket |
| Does a fork keep its lookups? | **No.** The child's storage prefix is its own session id, and `fork_service` copies messages and the summary but no objects. Offloaded tool results in a fork are already unreachable | Fix first (step 1) |
| Does a rewind leave a stale cut? | No. `_compaction_after_cut` clears the parked cut and refuses to rewind into summarized turns | Any new `pending*` field must join the lists that clear them (§4.4) |
| Can we write an object the lookup tool reads? | Yes. Storage is a plain key under the session prefix, framed as a 2-byte content-type length, the content type, then the bytes | The frame helper is private to Strands, so pin it with a round-trip test |
| Is the tool always there? | On every chat agent while the offloader is on and the bucket is configured. It is a deployment setting, so agents on one session agree | No pointer is written when it is off. `toolConfig` never changes |
| Is a lookup bounded? | A search is (4,000 tokens). **A call with no pattern returns everything,** and the offloader skips its own tool's results | Bound it for stored turns (step 2), or one call undoes the trim |
| Is the live list the original? | Not always. A restore after a pause shortens old tool results to 500 characters | Render the copy from stored history, not the live list |
| Would a return cut trigger a warm document offload? | Only if the lower trigger reached the `policy` snapshot, which `_offload_ceiling` reads | The snapshot keeps the level's own numbers |

## 4. Design

### 4.1 The stored turns

- **Content:** turns `0 … checkpoint` as plain text, from stored history minus rewound spans
  (`RewindState.visible`; outside a restore, `list_messages` returns the unfiltered list). Each cut's copy
  is complete, so one reference is enough. Attachments appear by name only. Offload references in old results stay
  as they are, so they still resolve.
- **Lines:** at most 500 characters. The lookup cuts its answer at a size, so a match deep in one long line would be
  cut off unseen.
- **Key:** `turns-{checkpoint}-{hash of the text}`. Objects never change, so re-deciding a cut, or a second agent
  deciding one, can't alter what an applied summary points at.
- **Pointer:** one line appended after `bound_summary` and the skills reminder, so compression can't drop it. It is
  persisted with the summary and restores byte for byte. Use the "direct" wording (Haiku 98 → 103 of 108,
  exploratory), and score it fresh in step 4.
- **When the write fails:** an ordinary cut goes ahead without a pointer, as today. An idle-return cut is not
  parked. It must be recoverable.
- **Lifetime:** 90 days, by the bucket rule that already covers this prefix.

### 4.2 When a trim is prepared

After the answer, in `update_after_turn`, once the level's policy is resolved:

```
T_return = 40,000, raised over a large system + tools prefix (over_fixed_prefix)
floor    = 12,500, if step 4 supports it; otherwise 20,000

prepare a trim when   the flag is on and the conversation is not in the holdout
                and   the conversation runs on the standard level
                and   the model is in a measured family (Sonnet 5.x to start)
                and   T_return + floor <= the level's ceiling
                and   the input is over T_return
                and   nothing is parked, or the parked trim is 10,000 tokens old
```

- **The size rule switches it off where it can't help:** a 100,000-token window (Haiku 5.5, 50,000 ceiling), or a
  prefix so large that the trim would start near the ceiling anyway. The family list is a constant beside the
  policy, and a family joins it with an eval row.
- **`standard` only.** `sooner` already cuts early, and someone who picks `later` is asking to keep more.
- **The prefix rule moves the trigger.** With a 15,000-token prefix, a 20,000 floor starts at 55,000, not 40,000.
  That is what the December test really ran. A 12,500 floor starts at 40,000.
- **Long-context opt-in turns it off.** That user asked to keep the history.
- **Headless runs keep it on.** It follows the deployment, not a user's choice.

### 4.3 When it is applied

Nothing new at the head of the turn. `apply_pending_compaction` promotes the parked cut on `cache_expired`,
`prefix_changed` or `hard_ceiling`, and the hard ceiling stays the level's own (150,000 on `standard` at 1M). So a
conversation that never pauses is re-written on a warm cache no earlier than today. No call is added before the
first token.

### 4.4 State

New optional fields on `CompactionState`: `pendingReason`, `pendingTurnsRef`, `pendingInputTokens`, `turnsRef`. All
three places that clear a parked cut by field name must clear the new ones: `_compaction_after_cut` (rewind and
fork), `_write_choice` (long-context opt-in) and the session manager's own `apply_rewind` / `apply_pending_compaction`.

Two things happen today when a cut is *decided* and must move to when it is *applied* for an idle-return cut,
because it may be replaced several times or never used: the `total_summarized_turns` and `compactionCount`
increments, and the `compaction` event.

### 4.5 Flag

`IDLE_RETURN_TRIM_ENABLED`, in development, off by default, written to the Runtime only while on. No SPA flag:
the only UI is the notice, which renders optional fields. `IDLE_RETURN_TRIM_HOLDOUT_PERCENT` (default 0) is an
experiment knob that goes away with the readout. Once finished, it is a feature switch.

Steps 1 and 3 need no flag: one is a fix, the other adds optional fields. Step 2 changes what every compacted
conversation sends, so the same flag gates it until step 4 passes.

## 5. Steps

Each is one PR.

| # | What | Main files | Proof |
|---|---|---|---|
| **1** | **Delete and fork cover stored objects.** A seventh cascade step lists and deletes `compaction-offload/{user}/{session}/`. A fork copies the objects its kept messages and summary reference. Move the prefix helper to `apis.shared`, since app-api can't import `agents/` | `delete_cascade.py`, `fork_service.py`, `tool_result_offload.py` | All three cascade callers delete the prefix and no other session's; a forked reference resolves; on dev, delete a conversation with an offloaded result and list the prefix |
| **2** | **Lookup on every cut.** Render, store, append the pointer, bound a full read of `turns-*` to 4,000 tokens with a "use a pattern" line, count those lookups on the cost row. Adds the flag, CDK, `platform.yml`, CLAUDE.md line and docs row | `turn_based_session_manager.py`, new `session/stored_turns.py`, `tool_result_offload.py`, `context_ledger.py` | Round trip through the real plugin; restore bytes equal live bytes; rewound turns absent; flag off is byte-identical; `toolConfig` digest unchanged; time from last token to `done`, before and after |
| **3** | **The notice and the tagged cut.** Emit `compaction` when a cut takes effect, with `reason`, `idleSeconds`, `tokensBefore`, `tokensAfter`, `recoverable`. Put the same facts on the `applied` ledger event **as numbers** (`idleReturn: 1`), because that ledger drops strings. SPA copy | `stream_coordinator.py`, `prompt_cache.py`, `compaction-summary.component.ts` | Frame order unchanged; the SPA, TUI and iOS parsers accept the event; a reload shows it |
| **4** | **Measure, then choose** (§6). Adds the replay, and arms for the 12,500 floor and `sooner` + lookup | `idle_return_eval.py` | The decision recorded here |
| **5** | **The trim.** §4.2 to §4.4, plus the holdout arm by session-id hash (the `prepare_arm.py` pattern, its own salt) stamped on cost rows | `compaction_policy.py`, `compaction_models.py`, `turn_based_session_manager.py`, `content_policy.py` | §7; smoke-regression pass; the turn-path I/O inventory unchanged without regenerating |
| **6** | **Prod readout.** 50/50 for two weeks, then the exit rule | readout script | §8 |

Steps 1 and 3 are independent. 2 needs 1, 4 needs 2, 5 needs 3 and 4.

Step 2's stored-history read is one Memory list after the answer but before `done`. If it adds more than 300 ms at
60 turns, move the whole decision after `done` as its own PR before going on.

**Measured 2027-01-01, from a laptop against dev, not from the Runtime.** A synthetic 60-turn conversation (240
messages, 560,000 characters) took 928 ms p50 to list (nine reads, 870 to 1,070), over three pages. Writing the
copy took about 185 ms once the client was warm, and rendering 2 ms. It runs on a thread beside the summary read and
any summary model calls, so the time added to `done` is only what outlasts them, and only on a turn that decides a
cut. **The 300 ms gate is not settled:** read `turnsStoreMs` on dev's `checkpoint` events, and `waited_ms` in the
`summarized_turns_stored` log line, before step 5. A store that takes over 5 seconds is abandoned and the cut goes
ahead without a pointer.

## 6. Step 4: the measurement

Sonnet 5.6, on the built lookup, summaries from real AWS Memory records where the run goes through dev.

| Arm | Why |
|---|---|
| Full history | Control |
| `standard` + lookup | Today plus step 2 |
| `sooner` + lookup | The option that needs no trim |
| Trim to 20,000 + lookup | What December tested |
| Trim to 12,500 + lookup | What the replay favours |

Questions: the 108 planted facts, plus new cases that need several facts at once, real prose, and an attached PDF.

- **Pass:** at most 5 of 108 facts lost against full history, no significant drop, and a cheaper return with lookups
  counted. This is December's rule.
- **Build step 5 only if** a trim arm passes and beats `sooner` + lookup on cost per conversation. Otherwise propose
  `sooner` as the default and stop.
- **Budget:** December's Sonnet half cost $16.29. Plan for about $20, with a $30 cap enforced by the script.

Opus gets the same run before it joins the family list.

## 7. Invariants to pin in step 5

1. Flag off, or in the holdout: same checkpoint, summary and bytes as today, with no pointer either.
2. A warm turn never applies a trim below the level's hard ceiling.
3. Re-deciding replaces the parked cut only. The applied checkpoint and anchor never move back.
4. Two agents on one session apply the same persisted cut.
5. An idle-return cut always has a stored copy.
6. Haiku 5.5, `sooner`, `later` and long-context conversations cut exactly when they do today.
7. A parked trim never makes document offload run on a warm turn.
8. Counts and the event reflect applied cuts only.

## 8. Rollout

1. **Dev:** flag on after step 2. Real pauses on dev, checked on `C#` rows: `applied` with `idleReturn`, the next call's
   write size, `compactionRewrite` set, no new `miss_avoidable`.
2. **Prod:** after step 5 ships in a release, holdout at 50. Add the line to #1798.
3. **Exit rule:** per-cut saving holds (tokens removed, priced on later calls, less lookups), and resend-style turns,
   thumbs-down and lookup rate are no worse than the holdout. "Resend-style" needs a content-free definition before
   the clock starts.
4. **If it fails:** remove the trim and keep the lookup. One flag covers both, so that is a code change, not a switch.

**Expected size:** the one-pager's production replay puts the trim at $268 to $324 per 28 days against today,
before up to $14 of decisions and $4 to $20 of lookups. That replay used a 25,000 floor and predates `sooner`, so
part of it is available without step 5.

## 9. Risks

- **More conversation text at rest.** Step 2 stores a copy of summarized turns for up to 90 days, in the bucket
  that already holds offloaded results. Step 1 has to ship first.
- **More summary calls.** Re-deciding every 10,000 tokens means 4 to 14 decisions per conversation in the replay, not
  1 or 2. Each is about $0.001 and delays `done`, not the answer.
- **Younger conversations lean on the weaker fallback summary,** since AWS Memory may have no record yet. That is
  where the lookup took Sonnet from 48 to 107 of 108 facts.

## 10. Not in this plan

A 1-hour cache, timers that cut in the background, a new recall tool, Haiku 5.5, mounting the TUI's notice, and
changes to what the levels mean.

## 11. Decisions for the developer

1. **The gate in §6:** accept "no trim if `sooner` + lookup is as good"? Recommended: yes.
2. **Floor:** 12,500 if it passes, otherwise 20,000? Recommended: yes.
3. **Step 1 on its own, now?** Recommended: yes. Both gaps exist today, with or without this feature.
