# Conversation rewind and fork

**Status:** Rewind (§4–§6) and fork (§7) built, delivery PRs 1–4, behind `SESSION_REWIND_ENABLED` /
`features.sessionRewind` and `SESSION_FORK_ENABLED` / `features.sessionFork`, both default on since
2026-11-17 (1.37.0, after running in prod from 1.32.0; feature switches; `=false` opts out). Spec
written 2026-10-03 against `develop` @ `ac4212a7`.

**As built (2026-10-29), where it differs from the text below:**
- The restore filter runs inside `TurnBasedSessionManager.list_messages`, only while the SDK's restore
  is reading (`_restoring`), which answers §4.3's *Verify*: the SDK's tool-use repair then runs on the
  filtered list. Every other caller, including the coordinator's message count, gets the physical list.
- The warm cut is `apply_rewind`, at the head of every turn before `apply_pending_compaction`, and it
  hands its row read to the compaction re-read so a turn still pays one GSI query. What the shared live
  list has been cut to travels with the list (`LiveConversation`, aliased by
  `_adopt_session_conversation`), so a sibling agent never cuts it twice. The row records each rewind's
  logical cut (`cuts`) so several rewinds before a send apply as one.
- Measured on dev: the first call after a warm rewind was a `hit` that read the same 12,651 tokens the
  rewound turn had read and wrote 28; its row carried `rewound: true` and `wastedUsd` 0.
- **Fork resolves §2.3 for the warm case without a sidecar (§9 Q1 stays open for cold restores).**
  The copy is verbatim and written with `extractionMode="SKIP"`, so §7.2's re-extraction question
  does not arise. The child records `forkedFrom` (with the parent's rewind epoch) and `rootSessionId`,
  and the SPA sends `affinity_session_id` on the fork's turns, so app-api pins them to the root's
  microVM (still per user). There, `_seed_forked_conversation` starts the fork's first turn from a
  deep copy of the parent's *live* list, LTM context included, when the coordinates line up
  (same live offset, same rewind epoch, same turn structure); otherwise it keeps the stored copy.
  Later turns stay in that microVM, so they never fall back to the lossy restore. The first cost row
  carries `forkedFrom` and `forkSeeded`. Measured on dev: the fork's first call was a `hit` reading the
  parent's full 12,650-token prefix and writing 28, and its second read 12,678. That run had no LTM
  context; the seed's handling of it is pinned by `test_fork_seed.py`.
- Fork not built: copying session files (§7.1), tool summaries and UI resources, sidebar "Forked from"
  provenance, and `rootSessionId` offload bucketing.
- **Rewind does not reach long-term memory (§7.3, measured 2026-11-04).** A rewound turn's facts
  are extracted about 60 s after the turn whether or not it is rewound, and they come back in new
  conversations. The disclosure (option A) shipped 2026-11-17 as an info toast after every rewind
  (`REWIND_MEMORY_NOTICE`, with a "Review memories" link to `/memories`), not in a confirmation,
  because Rewind has none. The "Forget them" offer (B2 + D) is not built.
- Not yet built: the Undo toast (§4.4), hiding Rewind on summarized messages (the endpoint refuses
  them with 409 and the SPA shows the reason), `rewindMissCount` / `rewindUsd` rollups (§6, the row
  flag is written), and the smoke-matrix rows (§8.1).
**Tracking issue:** #1421
**Flags (default ON, feature switches; `=false` opts out):** `SESSION_REWIND_ENABLED` / `CDK_SESSION_REWIND_ENABLED` /
`features.sessionRewind`, and `SESSION_FORK_ENABLED` / `CDK_SESSION_FORK_ENABLED` / `features.sessionFork`.
Two flags because the two halves ship separately (§8).

## 1. What the user gets

Two actions on every **user** message bubble, next to Copy, matching Claude Code's desktop app:

- **Rewind to here.** "Removes this message and everything after it." The conversation is cut just
  before the message, and the message's text goes back into the composer so it can be edited and
  resent. The session keeps its id, URL, title and sidebar position.
- **Fork from here.** "Starts a new session from this point. This one stays as it is." A new session
  is created holding everything *before* the message. The SPA navigates to it with the message's
  text in the composer. The original is untouched.

Both cut at the same point: just before a user message. A fork is a rewind into a new session. That
symmetry is deliberate. It gives both actions one set of rules about history, and the fork's first
turn is cache-identical to the rewind's (§3).

Out of scope for v1: rewinding to a point the compaction checkpoint has already summarized (§5.3),
undoing a rewind after something new has been sent (§4.4), forking from an assistant message,
voice sessions, and steering bubbles (a mid-turn steer is a text block on a tool-result message,
not a cut point).

## 2. The question this spec answers first: do rewinds and forks reuse the prompt cache?

**Yes, within limits that are set by Bedrock's cache rules and by how history is restored.**

Bedrock's prompt cache is not session-scoped. It is an exact-prefix match within one account,
region and model. A rewind or fork reads from cache whenever it sends the same prefix bytes the
original conversation sent, and the cache entry for that prefix is still alive.

### 2.1 What is cached on each request

Three cache points (`agents/main_agent/core/model_config.py:457`), four with a bound Memory Space:

| Point | Covers | TTL |
|---|---|---|
| `toolConfig` tail | tool specs | 5 min, or 1 h with `AGENTCORE_PROMPT_CACHE_STATIC_PREFIX_TTL=1h` |
| system tail | platform floor + instructions + date (day-stable, `utils/timezone.py`) | same as above |
| last user message (`strategy="auto"`) | the conversation history | 5 min, always |

The message-level point only matches entries within Bedrock's ~20-content-block lookback of the
new breakpoint (see the fan-out note in `model_config.py`).

### 2.2 Which history entries exist, and when they expire

Each model call writes one history entry: the prefix ending at that call's last user-role message
(the user text or the latest tool-result message). The **first** call of turn *k+1* reads, via
lookback, the entry the **last** call of turn *k* wrote, which refreshes it. Nothing touches that
entry again, because later turns read longer prefixes.

So: **a cut before user message *k* reads its history from cache if turn *k* — the turn being
replaced — started less than 5 minutes ago.** The new request is
`history[0 .. k-1] + new message`. The newest live entry ends at turn *k-1*'s last user-role
message, and the only blocks not covered are turn *k-1*'s final assistant reply plus the new
message. That is a few blocks, well inside the lookback.

| Cut | History | Tools + system |
|---|---|---|
| Before the latest user message ("edit my last message"), within 5 min | **Hit.** Writes only the last reply + the new message. | Hit |
| Further back, turn being replaced started < 5 min ago | Hit | Hit |
| Further back, older than that | Re-written at 1.25× | Hit if inside its TTL |
| At or before the compaction checkpoint | Different prefix (raw turns vs. summary), always re-written | Hit if inside its TTL |

Illustration at the default Haiku 4.5 Regional rates in CLAUDE.md, for 60k tokens of history: a
read costs about $0.007, a re-write about $0.083. The worst case is the same cost as resuming an
idle conversation today, so rewind and fork add no new class of spend. They make the cheap case
easy to reach.

### 2.3 Warm vs. cold restore: rewind is cache-safe, fork is best-effort

This is the part that decides the design.

The cache entries were written from the **live, in-memory** message list. A rewind on a warm
container can cut that same list in place, so the bytes match exactly. A fork, or any restore on a
cold container, rebuilds history **from stored events**, and that rebuild is not byte-identical to
the live list today:

1. **Long-term-memory context is sent but not stored.** `retrieve_customer_context` inserts a
   `<user_context>` block at the head of the user message
   (`turn_based_session_manager.py:488`). That runs after the message was persisted, and
   `tests/agents/main_agent/session/test_memory_retrieval_prefetch.py:118` asserts the block is
   *not* in the stored event. Every cached entry built from a user message that received LTM context
   therefore contains bytes no cold restore can reproduce.
2. **Restore runs sanitizers and pairing repair; live accumulation does not.** The docstring of
   `_adopt_session_conversation` (`apis/inference_api/chat/service.py:208`) records this as the
   reason re-restoring is rejected there: "the same conversation can serialize differently
   depending on the path that produced it."

Consequences:

- **Rewind on a warm agent:** history hit, per §2.2.
- **Rewind on a cold container:** history miss if (1) or (2) applies. Any cold restore misses the
  same way today, so this is not a regression.
- **Fork:** always a cold rebuild. Tools and system prompt hit. **History hits only when no kept
  user message received LTM context and the sanitizers changed nothing.** With LTM retrieval on in
  prod, expect a history re-write on most forks of conversations past their first few turns.

Making fork history byte-stable means fixing (1) for every cold restore, not only forks. One option
is to persist the injected LTM text as a sidecar keyed by message index and re-insert it at restore.
That is a change to the turn path with a TTFT cost and is a decision in its own right (§9, Q1). v1
ships forks without it and **measures** the hit rate (§6) before anyone pays to improve it.

## 3. Invariants

1. **A retained message's bytes never change.** Cutting removes a suffix. Nothing before the cut
   point is re-serialized, re-truncated or re-ordered.
2. **Message indices are never reused.** Message ids are positional (`msg-{sessionId}-{index}`,
   `apis/shared/sessions/messages.py:212`), and cost rows, feedback, `displayText`, tool summaries,
   UI resources and artifact provenance (`producedByMessageIndex`) all key on that index. A rewind
   that let a new message take a rewound message's index would attach the old message's feedback
   and metadata to the new one.
3. **Spend is never un-spent.** Cost rows of rewound turns stay, and keep counting toward quota
   and the session's lifetime `totalCost`. A fork does not inherit the parent's cost; its own calls
   are its own.
4. **Nothing is added to the turn path.** Rewind state rides the session row the restore already
   reads for compaction state; filtering is in-memory. Fork's copying runs in app-api, off the turn
   path. (TTFT budget, CLAUDE.md.)
5. **Per-session state is re-read per turn, never cached on an agent instance.** A rewind made
   while an agent is cached must reach that agent on the next turn (CLAUDE.md, #741, #751).

## 4. Rewind

### 4.1 Storage: tombstoned spans, not deletion

AgentCore Memory events are append-only per session. A rewind does **not** delete events. It adds a
span to a new `rewind` attribute on the session's metadata row (static SK, the same item that holds
`compactionState`):

```
rewind: {
  epoch: 3,                      # bumped on every rewind
  spans: [[6, 10], [12, 14]],    # half-open [start, end) in PHYSICAL event order
  updatedAt: "…"
}
```

**Physical** index = position in `list_messages` order, the same order `GET /messages` and the
per-turn message-index base (`_start_history_count`, `stream_coordinator.py:3248`) already use.
**Logical** index = position after removing spanned events, which is what the agent sees.

A new span always runs from the cut point to the current physical end. That keeps every logical
index *below the cut* unchanged across any number of rewinds, which is why compaction state, kept in
logical indices, stays valid (§5).

The span hides events from the conversation only. Long-term memory has usually already extracted
them, and a span cannot undo that (§7.3).

Why not delete: deletion makes indices reusable (breaks invariant 2), gives up undo, and still has to
clean feedback/metadata rows by index. Why not fork-and-replace: the session id changes, which
breaks links, project task crumbs and anything else holding the id. It also pays for a full copy on
every edit, and inherits fork's cold-restore cache problem (§2.3) on the most common action.

### 4.2 The endpoint

`POST /sessions/{session_id}/rewind` in app-api (`get_current_user_from_session`), body
`{ messageId }`. The message must be a user text message (a valid cutoff,
`_find_valid_cutoff_indices`, `turn_based_session_manager.py:2037`) and visible.

1. Take the session's single-flight lease, or answer 409 while a turn is streaming.
2. Append the span, merge overlaps, bump `epoch`, and apply the compaction rules (§5) — one
   conditional `UpdateItem`.
3. Clear any `PendingInterrupt` breadcrumb and paused-turn snapshot whose turn falls inside the
   span. The paused turn no longer exists.
4. Return `{ nextMessageIndex, prefillText, rewoundMessageIds }`. `nextMessageIndex` is the physical
   event count; `prefillText` is the message's `displayText` (not raw content, which may carry the
   `[Attached files: …]` marker).

### 4.3 Restore and the warm agent

- **Cold restore:** right after `super().initialize()` loads the events, before compaction is
  applied, drop spanned events. The cut is always just before a user message, so the retained tail
  ends on a complete assistant message and pairing repair has nothing new to fix. *Verify:* the
  SDK's repair runs inside `super().initialize()` on the unfiltered list. It must not insert or
  remove messages in a way that shifts physical positions. If it does, filter at the load call
  instead.
- **Warm agent (the important path):** the per-turn re-read that adopts compaction state
  (`_adopt_persisted_compaction_state`, `:1029`) also reads `rewind.epoch`. If it moved, cut the
  live list **in place** (`messages[:] = messages[:k - live_offset]`). Slice assignment keeps the
  `_adopt_session_conversation` alias, so every cached agent for the session sees the cut, and it
  re-serializes nothing — invariant 1, and the reason a warm rewind is a cache hit. That function's
  length guard ("a live instance trails what was restored") must treat a shorter list after an
  epoch change as expected.
- *Verify:* whether Strands' own `message_id` counter (used on append) is read back for ordering
  or de-duplication. With spans, newly appended events get message ids that collide with spanned
  ones. That is harmless if the id is write-only.

### 4.4 Undo

Removing a span is safe only while nothing has been appended after it. Logical indices of later
messages would otherwise shift under the compaction state. v1 offers an **Undo** toast until the
next send; the endpoint refuses the undo (409) once the physical count has grown past the span.

## 5. Compaction state under a cut

Compaction indices (`checkpoint`, `truncation_anchor`, `pending_checkpoint`) are absolute indices
into the loaded list, which after §4.3 is the logical list. For a cut at logical index *k*:

1. **`truncation_anchor = min(anchor, k)`.** Required, not cosmetic: truncation applies strictly
   below the anchor (`_apply_compaction`, `:820`). An anchor left above *k* would truncate the
   *new* messages that take indices *k…* on a later restore, which breaks invariant 1. Lowering it to
   *k* changes nothing below *k*: those messages were already below the old anchor.
2. **Clear `pending_*`.** A parked cut computed over the rewound history is stale. Clearing costs
   nothing; the policy recomputes it after the next turn.
3. **Cut at or before `checkpoint` — refused in v1.** The summary covers messages up to the
   checkpoint, and the prior checkpoint is not stored, so there is nothing correct to roll back to.
   Resetting to raw history could exceed the context window before the post-turn policy runs. The
   SPA hides Rewind and Fork on summarized messages (the compaction badge already knows where the
   checkpoint is) and the endpoint answers 409. Phase 2 would keep a bounded checkpoint history,
   bearing in mind the 400 KB item limit.
4. `updatedAt`, `armed`, `policy`, `lastPrefixKey` are untouched.

## 6. Observability: make the cache claim provable

Without a marker, a rewound turn will be **misclassified as waste**. `classify_cache_status`
(`apis/shared/observability/prompt_cache.py:178`) compares against the session's previous call. After
a rewind past the history TTL, the call reads tools + system and re-writes history, so
write > 3 × read (`PARTIAL_MISS_WRITE_READ_RATIO`) inside the TTL of the *previous* call, which is
classified as `partial_miss` and priced into `wastedUsd`. That re-write is unavoidable.

- Stamp `rewound: true` (and the `epoch`) on the first `C#` row after a rewind, and `forkedFrom:
  <parentSessionId>` on a fork's first row. Treat them like `agentSwitched`: counted, and exposed
  as `rewindMissCount` / `rewindUsd` (and `fork…`), but subtracted from unexplained waste.
- These two fields are also how the §2.3 claims get checked on dev and prod: hit rate on the first
  post-rewind call split by warm/cold, and on forks split by whether LTM context was present.

## 7. Fork

### 7.1 Storage: copy, don't point

`POST /sessions/{session_id}/fork`, body `{ messageId }`. It creates a new session and **copies**
the visible events before the cut, rather than storing a pointer to the parent.

- A pointer would add a second `list_events` to every restore of the child (TTFT), make
  `GET /messages` and the message-index base two-session aware, and break when the parent is
  deleted: session delete hard-deletes its events (`session_service.py:397`).
- Copying costs one `CreateEvent` per event, once, in app-api. Run them concurrently with each
  event's **original `eventTimestamp`**, so list order and `count_created_before` are unchanged.
  The child's physical indices are then contiguous `0..k-1`: no spans, and logical equals physical.

What gets copied:

| Item | Copy? | Note |
|---|---|---|
| Message events before the cut | Yes | Payload bytes verbatim |
| Strands SESSION / AGENT state events | **Yes** | Without them the SDK takes its new-session branch and loads no history (`initialize` docstring, `:664`). Rewrite the embedded session id |
| `compactionState` | Yes | Verbatim, then apply §5 at *k*. A fresh state would mean checkpoint 0 (full history instead of summary) and anchor 0 (untruncated tool output): a guaranteed history miss |
| Agent / project / Memory Space binding, model | Yes | A different config is a different prefix, and a different agent |
| `displayText`, tool summaries (`TSUM#`), UI resources for indices < *k* | Yes | Display parity on reload |
| Session files (S3 + metadata) | **No**: read through to the parent and root | Shipped without the planned `CopyObject`. The fork's restore, its `document_read` gate, listing and `query` search, the planner's conversation-files read and the re-index of evicted documents on open read the caller's own upload rows on the fork, then on `forkedFrom.sessionId`, then on `rootSessionId` (`apis.shared.sessions.fork.ancestor_session_ids`), taken from the session row each already reads. The attachments KB keeps a document under the session it was attached in, so a fork's search widens only the session clause (`in` over those ids), never the owner clause. Deleting the root deletes its files, and the fork's blocks then fall back to placeholders. A file attached in a middle generation of a fork of a fork is not reached |
| Offloaded tool results (`compaction-offload/{user}/{session}/`) | Yes, the ones the copied messages or summary refer to | The Runtime resolves a reference under the session's own prefix, so without a copy `retrieve_offloaded_content` finds nothing in a fork. Best-effort: a failed copy leaves that reference unresolved and the fork still opens (`apis/shared/sessions/offloaded_results.py`) |
| Cost rows, feedback, pending interrupts | No | Invariant 3; feedback belongs to the parent's messages; a paused turn cannot be forked |
| Title | `"<title> (fork)"` | No Nova call |

Plus two child-only fields: `forkedFrom: { sessionId, messageIndex }` (sidebar "Forked from …"
link, §6 marker), and `rootSessionId`. Document offload buckets on `session_id`
(`document_offload.py:115`). At the default 100% rollout that is a no-op, but under a partial rollout
a fork could change arms and age documents differently. Bucket on `rootSessionId` instead.

### 7.2 Long-term memory side effect (open)

Copied events are new events to AgentCore Memory, so the semantic, preference and summary
strategies will extract from them again. Summary records are session-scoped, so the child getting
its own is correct. Semantic and preference records are actor-scoped and consolidated, so a
re-extraction probably merges into existing records, but that is unverified. **Measure on dev before
the fork flag turns on** (§9, Q2): count the actor's records before and after forking a long
conversation, and price the extraction against the AgentCore pricing page.

### 7.3 Long-term memory after a rewind (measured 2026-11-04, open)

Rewind hides messages from the conversation. It does not hide them from long-term memory. By the
time most users rewind, AgentCore Memory has usually already extracted the rewound turn into the
user's semantic and preference records, and those records reach later conversations through
`retrieve_customer_context` like any others. This section records what happens today, measured
on dev, and the options for closing the gap. Nothing here changes rewind's behaviour yet.

#### What happens today

A rewind writes a span on the session row and nothing else (§4.1). The events stay in short-term
memory, and their extraction was queued when they were written, so rewind cannot stop it. Nothing
on the rewind path touches long-term records. The only code that deletes records is session delete,
which purges the session's **summary** records only (`SessionService._purge_session_summaries`).
Semantic and preference records stay, because they carry no source session
(`memory-baseline-decision.md`, Phase 0.2 item 2).

Controlled test on dev, one user, memory mode "on", default Haiku 4.5. Each conversation had a
neutral first turn and then a second turn stating a synthetic fact. The second turn was then
rewound:

| | A: rewind after extraction | B: rewind immediately |
|---|---|---|
| Fact turn finished → rewind | 84 s | **0.65 s** |
| Fact turn finished → records listed | 63 s | 62 s |
| Records extracted from the rewound turn | 2 semantic, 1 preference | 2 semantic, 2 preference |
| Summary records holding the fact | 2 (session-scoped) | 2 |
| Records still present after the rewind | yes, 6 min later | yes |

Then a third, new conversation (C), about 2 minutes later:

- "Where is our weekly team meeting held?" got "Based on your user context, your weekly team
  meeting is held in a room called the **Quartz Lantern**." That fact was stated only in A's
  rewound turn.
- "What should I order at the coffee shop?" got "Order your usual cardamom oat cortado". That
  fact was stated only in B's rewound turn.
- B's hazelnut allergy did not come back. Its preference record scored under the 0.40 retrieval
  cut for that question. That is a retrieval miss, not protection.

Readings:

- **Rewinding faster does not help.** B was rewound well inside the extraction window and leaked
  exactly as much as A. Extraction reads the stored events, and a rewind never removes them. The
  ~60 s lag matches the Phase 0 audit's ~70 s.
- **Nothing expires the residue.** Long-term records have no TTL. They stay until someone deletes
  them, either the user on `/memories` or session delete for summaries.
- **Residue can reinforce itself.** In an earlier dev pair (2026-11-03/04), a conversation's reply
  restated a remembered preference. Consolidation then rewrote the actor's records under **new
  record ids**, with text saying the fact was "confirmed again" at the new conversation's
  timestamp. Conversation C restated both facts but produced no new records within 4 minutes, so
  this does not happen every time. Two consequences follow. A cleanup that runs after the next
  conversation has already used the residue can be too late. And a record id saved at rewind time
  does not reliably point at the record later.
- **The service cannot attribute a record to the events it came from.** A built-in strategy's
  records carry only system metadata (`recordType`, `strategyType`, `createdAt`, `updatedAt`).
  `ListMemoryExtractionJobs` returns only *failed* jobs (its status enum is `FAILED`), so the
  event ids a job processed are visible only when the job failed. No API answers "which records
  came from event X".
- **A note on the report that started this.** The 2026-11-03 "2-week unit" recall was not rewind
  residue. The session row's span hid the "add a lab activity" turn at 18:47:09Z, and "Actually,
  make it a 2-week unit instead" was the *replacement* message, sent one second later and still
  visible. A new conversation recalling it was long-term memory working as designed. The gap is
  real, but the controlled test above is what shows it.

#### Options

| | What it does | Precision | Cost | Latency | Verdict |
|---|---|---|---|---|---|
| **A. Disclose** | Rewind's confirmation and docs say that anything already learned from these messages stays in Memories, with a link to `/memories` (which already lists and deletes records) | n/a | none | none | **Do now** |
| **B1. Exact attribution** | Tag every event with a per-turn (or per-session) key, declared `STRICTLY_CONSISTENT` in each strategy's `memoryRecordSchema` and in `indexedKeys`. Then delete by `metadataFilters` | Exact | Consolidation never merges records across different key values. So a fact stated in 10 turns becomes 10 records, which grows storage ($0.75/1k records-month) and lets duplicates crowd out `topK=10`. Indexed keys can never be removed, and changing the strict keys isolates every existing record. Not available on summary strategies | none on the turn path | **Rejected.** It breaks the consolidation that makes records useful. AWS's own guidance is not to put per-interaction values in metadata |
| **B2. Match and delete** | After a rewind, in app-api and off the turn path: for each rewound user message, `RetrieveMemoryRecords` in the semantic and preference namespaces with that message's text as the query, filtered to `updatedAt` AFTER the rewound span's first event. Delete what scores ≥ a cut | Measured on A and B: the 7 residue records scored 0.51–0.72. Every other record, in or out of the time window, scored ≤ 0.38, so a cut near 0.45 caught exactly the 7. But these were distinctive synthetic facts. A record that consolidation merged from rewound and kept turns would match too, and deleting it would also lose the kept fact | 2 retrievals per rewound user message, ≈ $0.001 per rewind at $0.50/1k, plus one `BatchDeleteMemoryRecords` | 250–380 ms per retrieval, measured. The check must wait until extraction has landed, ~90 s after the span's last event | **Build as an offer, not an automatic delete** (below). A delete is irreversible, and §4.4's Undo cannot bring back deleted records |
| **C. Defer extraction** | Write every event with `extractionMode="SKIP"` (the per-manager `_SkipExtractionClient` already exists). Once a turn is settled (a later turn was sent, or the session has been idle N minutes), send its visible text to `IngestData` with the same `actorId` and `sessionId`. Rewound turns are never sent | Exact for any rewind made before the turn settles. A rewind after that leaks as it does today | `IngestData` has no listed price. It also needs a settle trigger: an idle sweep (a schedule plus a Lambda, or a delay queue) against a dev resource budget of 432 of 500 | Every fact reaches other conversations N minutes later than today's ~60 s. The turn path is untouched only if ingestion runs after the stream | **Not now.** It is the only exact fix, but it changes extraction for every conversation to address something only rewinds cause. Extraction quality from `IngestData` payloads is also unverified, because the payload must carry enough context. Revisit if prod rewinds cluster within a few minutes of the turn *and* users report residue |
| **D. User-visible memory edit** | The `/memories` dashboard, which already exists, linked from where the rewind happened | User decides | none beyond B2's lookup | none | **Combine with B2** |

#### Recommendation

1. **Now (option A, shipped 2026-11-17 as a toast after each rewind):** a single sentence in the
   Rewind confirmation or tooltip: "Anything already
   saved to your memories from these messages stays there. Review memories." Add the same
   sentence to the docs-site page for rewind. It costs nothing, and it is true whichever option
   follows.
2. **Next, behind an in-development flag (B2 surfaced through D):** a read-only, owner-scoped
   app-api endpoint, for example `GET /sessions/{id}/rewind/memories`, computed on read from the
   row's latest span and its events, with nothing stored. It returns the candidate records B2
   finds. After a rewind, the SPA calls it once the span's last event is ~90 s old. If there are
   candidates, the SPA offers "This conversation saved N memories from the messages you rewound:
   Forget them / Keep". Forget calls the existing `DELETE /memory/{record_id}`. The cost is about
   $0.001 per rewind and nothing on the turn path. It keeps the user in charge of the one case
   B2 gets wrong (a merged record). It also closes the window before the next conversation
   reinforces the residue.
3. **Before choosing between that and C:** measure, read-only, how soon after the rewound turn
   prod users rewind. That is the row's `rewind.updatedAt` minus the rewound user message's event
   timestamp. Dev has only 5 rewinds, all of them tests. If most rewinds come within a minute or
   two, C's deferral would have to be short to catch them and still leave extraction lagging, so
   the offer stays the better trade.

Out of scope here, and the same kind of gap in a different store: the conversation archive and
index (`apis/shared/conversation_archive/`) has no reference to rewind spans, so rewound turns are
probably still matched by conversation search. That is unverified and needs its own check. Fork
does not have this problem for the messages it copies (§7.2, written with `extractionMode="SKIP"`).
Incognito conversations have no residue to clean, because their events are never extracted.

## 8. Delivery

| PR | Scope | Flag |
|---|---|---|
| 1 | Backend rewind: `rewind` attribute, endpoint, cold filter, warm in-place cut, §5 rules, `GET /messages` filtering + `nextMessageIndex`, §6 markers | `SESSION_REWIND_ENABLED` |
| 2 | SPA rewind: hover action on user bubbles, composer prefill (route-keyed draft), Undo toast, hide on summarized messages. **Message ids:** the SPA derives the next id from `currentMessages.length` (`message-map.service.ts:213`, `stream-parser.service.ts:825`); switch both to the server's `nextMessageIndex` | `features.sessionRewind` |
| 3 | Backend fork: copy (§7.1), `forkedFrom` / `rootSessionId`, offload bucketing | `SESSION_FORK_ENABLED` |
| 4 | SPA fork: action, "Forking…" state, navigate, sidebar provenance | `features.sessionFork` |

Rewind ships first: it is the more common action and the one with the strong cache story.

### 8.1 Tests that carry the invariants

- **Byte equality (the key test), rewind:** run a conversation through the live path, capturing the
  exact `messages` sent on turn *k*'s first call. Rewind to *k*, restore warm and cold, and assert
  `fingerprint_canonical_json(history[:k])` equals the captured prefix minus message *k*. The cold
  case runs with LTM retrieval returning nothing; a second cold case with LTM context asserts the
  known mismatch, so a later fix (§9 Q1) flips it deliberately.
- **Byte equality, fork:** the same, against the child's cold restore.
- **Anchor clamp:** anchor above *k*, rewind, append two turns, restore twice; the new turns are
  never truncated and the two restores are identical.
- **Index uniqueness:** rewind, send, and assert the new message's id, cost row and feedback key
  differ from every rewound message's.
- **Alias:** two cached agents for one session (`@`-mention), rewind, next turn on either sees the cut
  (extends `test_second_cache_key_for_a_session_shares_the_conversation`).
- **Smoke matrix (`scripts/smoke_turns.py`):** rows for rewind-last within TTL (expect `hit`),
  rewind-older after TTL (expect `rewound` and no `wastedUsd`), and fork (expect `forkedFrom`; record,
  don't assert, the history outcome until Q1 is settled). Add rewind/fork to
  `docs/testing/smoke-regression.md`.

## 9. Open questions

1. **Persist LTM context so cold restores are byte-stable?** This would make forks and cold rewinds
   hit, and it also fixes ordinary cold restores inside the TTL. It needs a sidecar read on the
   restore path, which has a TTFT cost and must be measured. Decide after §6 shows how often forks
   actually miss for this reason.
2. **LTM re-extraction on fork copies** (§7.2): duplicate records? Cost per fork?
3. **CreateEvent throughput** for copying a long conversation (a few hundred events) inside an
   interactive request: AgentCore TPS limits and wall time. If it is too slow, the fork becomes
   async with a "Preparing fork…" state.
4. **Rewound artifacts and files.** v1 keeps them: they exist, and the user may want them. Revisit if
   users expect rewind to remove them.
5. **Shared Projects sessions.** v1 is owner-only, like every session route. Whether a member may fork
   a project thread they can see is a Projects decision (§9.6 of that spec governs degraded
   harnesses, and a fork inherits the binding).
6. **Long-term memory residue after a rewind** (§7.3). Should the offer to forget saved memories
   ship, and should extraction be deferred instead? Decide after measuring how soon after the
   rewound turn prod users rewind.
