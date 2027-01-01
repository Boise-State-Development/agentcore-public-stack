# Compaction threshold settings: a user picks how soon, an admin sets the default

**Status:** PR-1 built 2026-12-28 (settings, resolver, flag, admin routes). PR-2 built 2026-12-29 (Runtime wiring): conversations follow the admin's default level. PR-3 built 2026-12-29 (the admin tab). PR-4 built 2026-12-29 (the user setting). PR-5 built 2026-12-30 (costs by level, settled numbers). PR-6 built 2026-12-30 (the long-context opt-in's backend, §3.11); PR-7 built 2026-12-30 (its control in the context meter, and the admin switch).
**Owner:** Phil Merrell
**Flag:** `COMPACTION_SETTINGS_ENABLED` (in development, default off) · SPA `features.compactionSettings`
**Related:** `compaction-model-relative-thresholds.md` (the policy this spec makes configurable: ceiling, floor, hard ceiling, hysteresis, paid-when-free apply) · `compaction-over-threshold-cache-spiral.md` · `unified-attachment-delivery.md` §5.2 (`document_budget = 0.5 × chat_ceiling`) · `admin-model-assignments.md` (the `SYSTEM#TASK_MODELS` item this copies) · `proactive-trust.md` §6.1 (the `NOTIFY_PREFS` item this copies) · `turn-path-ttft.md` (C3, I5) · `release-ledger.md`

---

## 1. What this is for

Today every conversation compacts at the same point, set at deploy time by environment
variables on the AgentCore Runtime. Two groups want something else:

- **Users** who want more of the conversation kept word for word (long drafting sessions,
  code review) and accept that each turn costs more. Others want the opposite: a cheaper,
  faster conversation that summarizes sooner.
- **Admins** who want to change the deployment's default without a CDK deploy, and decide
  whether users may change it at all.

**The hard requirement: with nothing set, nothing changes.** No admin item and no user item
must resolve to exactly the thresholds the Runtime resolves today, for every model, byte for
byte in the persisted `compaction.policy` snapshot. That is the first test in PR-2.

## 2. How compaction decides today (verified 2026-12-19 on `develop` @ a7aafb228)

`CompactionConfig.from_env()` (`agents/main_agent/session/compaction_models.py`) reads the
`AGENTCORE_MEMORY_COMPACTION_*` variables, falling back to `Defaults` in
`agents/main_agent/config/constants.py`. `CompactionPolicy.resolve(config, window)`
(`compaction_policy.py`) turns them into three numbers per model, from the catalog's
`maxInputTokens`:

| Number | Formula | Default knobs |
|---|---|---|
| **ceiling** (trigger) | `min(window × CEILING_RATIO, CEILING_CAP_TOKENS)` | ratio 0.5, cap 100,000 |
| **floor** (target after a cut) | `ceiling × FLOOR_RATIO` | ratio 0.25 |
| **hard ceiling** (forces a cut while disarmed) | `min(window × HARD_CEILING_RATIO, ceiling × HARD_CEILING_MULTIPLIER)` | ratio 0.7, multiplier 1.5 |

Plus `PROTECTED_TURNS = 3`, the `over_fixed_prefix` raise for a big system + tools prefix
(§3.1a of the parent spec), and the fixed `TOKEN_THRESHOLD = 100,000` used when the window
is unknown.

What that gives today:

| Model window | Ceiling | Floor | Hard ceiling |
|---|---|---|---|
| 100k | 50,000 | 12,500 | 70,000 |
| 200k | 100,000 | 25,000 | 140,000 |
| 1M | 100,000 | 25,000 | 150,000 |

Who reads the config, and when:

| Reader | When | Turn path? |
|---|---|---|
| `session_factory` → `TurnBasedSessionManager.compaction_config` | built once per session manager | at agent build, cached with the agent |
| `update_after_turn` → `CompactionPolicy.resolve` | after the turn's last model call, before `compaction` / `done` | **no**, it's after the first token |
| `apply_pending_compaction` | head of turn | reads the persisted `pendingHardCeiling`, not the config |
| `_offload_ceiling` (document offload) | head of turn | reads the persisted `policy` snapshot, falls back to the config |
| `routes._chat_ceiling` → token plan `document_budget` | before the first token (map stage B11) | **yes**, env reads and arithmetic only today |
| `admin/costs/diagnoses.compaction_token_threshold` | admin session profile | no |

No deployment workflow sets the threshold variables, so app-api (which reads its own environment
for the admin preview) and the Runtime agree. A Runtime given one by hand shows different numbers
than the admin page.

Two facts shape the design. First, the cut decision is already made after the turn, so
reading a per-user value there costs no time to first token (TTFT). Second, the session
manager is cached on an agent, and one session can be served by more than one agent. So a
per-user value **must not be stored on the manager's `compaction_config`**. It has to be
resolved on every turn (CLAUDE.md: "never cache session state on an agent instance").

## 3. Design

### 3.1 Levels, not raw numbers, for users

Users see one choice, **When to summarize earlier messages**, with three levels:

| Level | User copy | Ceiling ratio | Ceiling cap | 200k window → ceiling / floor / hard | 1M window → ceiling / floor / hard |
|---|---|---|---|---|---|
| `sooner` | "Sooner: summarizes earlier, so replies work from a shorter conversation" | 0.4 | 50,000 | 50k / 12.5k / 75k | 50k / 12.5k / 75k |
| `standard` | "Standard: a balance that suits most conversations" | **0.5** | **100,000** | 100k / 25k / 140k | 100k / 25k / 150k |
| `later` | "Later: keeps more word for word, can cost more per message" | 0.6 | 200,000 | 120k / 30k / 140k | 200k / 50k / 300k |

On a 100k window (Haiku 5.5) `sooner` is 40k / 10k / 60k. Its ratio was 0.25 until PR-5: a 25k trigger cut every
few turns and made fast conversations dearer than `standard` (§6.2). The user copy makes no cost claim for
`sooner`, because the saving depends on the pauses. The admin tab says "usually costs less".

`standard` is today's policy exactly. Its numbers come from the environment and `Defaults`,
never from a copy in the new code, so a deployment that overrode an env var still gets that
override as its `standard`. The `sooner` and `later` numbers were settled by measurement (§6.1, §6.2).

Most curated models have a 1M window, where `later` doubles the trigger. It is not a free choice:
the 2026-09-15 replay of 20 heavy Sonnet 5 sessions priced a 200k/50k policy 43% above 100k/25k on
the input side (`Defaults.COMPACTION_CEILING_CAP_TOKENS`).

**A built-in level never crosses `standard`.** If an environment variable or the admin puts
`standard` below `sooner`'s numbers or above `later`'s, that level takes `standard`'s number, so the
labels stay true.

**When the window is unknown** the policy uses the fixed `TOKEN_THRESHOLD`. A level's cap may lower
it (`sooner` triggers at 50k) but never raise it, because nothing says a larger prompt fits. `later`
is then the same as `standard`.

Floor ratio, hard-ceiling ratio, multiplier and protected turns are **shared across levels**.
A level moves *when* compaction fires. How deep a cut goes stays the policy the parent spec
tuned, because "deeper and rarer beats shallower and more often" (parent spec §1) holds at
every ceiling.

Why levels and not a token slider:

- Users don't think in tokens, and one number means a different amount of conversation on
  each model. A level is relative to the model, like the policy itself.
- Raw numbers let a user pick a ceiling that spirals (a ceiling under the fixed prefix, or a
  floor above the ceiling). Levels are checked once, when the admin saves them.
- A small, fixed set keeps the ledger readable: cost per turn can be split by level (§3.8).

**No "off" level.** A conversation that never compacts fails at the model's window, and
before that it bills every turn at the largest prefix. That's a non-goal (§8).

### 3.2 What an admin sets

One deployment-wide item, edited on a new **Compaction** tab beside Task models on the
admin Models page (`/admin/manage-models`), under `admin.models` scope:

- **Default level:** `sooner`, `standard` or `later`. The default is `standard`.
- **Let users choose:** on or off. The default is on while the flag is on. When it's off,
  every conversation uses the default level and the user setting is hidden.
- **Levels users may pick:** a subset that always contains the default. An admin can offer
  `sooner` and `standard` but not `later`, for example.
- **Advanced, per level:** ceiling ratio and ceiling cap.
- **Advanced, shared:** floor ratio, hard-ceiling ratio, hard-ceiling multiplier, protected
  turns.
- **Reset to deployment default:** deletes the advanced overrides, so the numbers come from
  env and `Defaults` again.

Validation runs on write and again on every read, so the two can't disagree. That's the
`eligibility_problem` pattern from task models. A read that fails validation falls back to
env and `Defaults` and logs a warning. The rules:

| Field | Allowed | Why |
|---|---|---|
| ceiling ratio | 0.1–0.65, and below the hard-ceiling ratio | the hard ceiling must sit above the trigger |
| ceiling cap | 20,000–500,000 | below ~20k a normal system prompt + tools prefix leaves no history; `over_fixed_prefix` would raise it anyway |
| floor ratio | 0.1–0.6 | the parent spec's hysteresis needs room under the ceiling |
| hard-ceiling ratio | ≤ 0.9 | headroom under the window for the turn's own output and tool results |
| hard-ceiling multiplier | 1.1–3.0 | |
| protected turns | 1–10 | |
| level order | `sooner` ≤ `standard` ≤ `later` on both ratio and cap | the labels must stay true |

The two rules that span fields (level order, and ratio below the hard ratio) are checked only when
the admin set a number, so an unusual environment never invalidates an item that only picks a level.

### 3.3 Precedence, per turn

```
effective level = user's level   if the flag is on, users may choose, and the level is allowed
                = admin default  otherwise
                = standard       when there is no admin item

level numbers   = admin advanced override for that level, if set
                = env / Defaults for standard; the built-in sooner/later table otherwise

shared numbers  = admin advanced override, if set
                = env / Defaults
```

**Unattended runs use the admin default.** A turn on a headless session (`is_headless_session`:
the quiet watcher, scheduled prompts, background workflow steps) passes no user level, because
nobody is watching the conversation to judge the trade-off.

**A Shared Project conversation uses the level of the member running it.** It is their conversation
and their quota.

A user whose saved level is no longer allowed falls back to the admin default without an
error. Their item is kept, so it applies again if the admin re-allows the level. The
settings page shows "Your organization has set this" whenever the user's choice isn't the
one in force.

`COMPACTION_MODEL_RELATIVE_ENABLED=false` (legacy mode) and `COMPACTION_ENABLED=false` both
win over everything. In legacy mode levels have no effect and the settings UI says so.
Nothing in this spec turns compaction on or off.

### 3.4 Long-context price cards cap the ceiling for raised levels

Some models bill a large prompt on a second rate card (CLAUDE.md: Haiku 5.5 bills every
bucket at 5× once a prompt passes 100,000 tokens, and the OpenAI family bills 2× past 272K).
A `later` ceiling on such a model would push turns onto that card without the user knowing.

**Rule** (`CompactionPolicy.under_long_context`): for a level whose ceiling is above `standard`'s
on that model, when its hard ceiling reaches the catalog row's `longContextThresholdTokens`, the
hard ceiling is held one token under the line and the ceiling to the hard ceiling divided by the
multiplier. The result never triggers earlier than `standard`: a line at or below `standard`'s own
hard ceiling gives exactly `standard`. `standard` itself is never clamped, so today's behaviour is
unchanged.

**It runs after `over_fixed_prefix`, on both policies.** That step raises the ceilings over a large
system + tools prefix, so clamping before it would let `later` cross the line again.

What it does on the curated rows today: nothing. Haiku 5.5 is catalogued at a 100k window, so
`later` moves its trigger from 50k to 60k and keeps the 70k hard ceiling, all under its 100k line.
The OpenAI rows are catalogued at 272k, where `later` is 163k with a 190k hard ceiling. It matters
for a row whose window is set above its line, and for a session with a very large tool prefix.

`standard` needs no clamp of its own on those rows for the same reason. The one way across the line
is a tool prefix that compaction can't cut, and those calls are priced honestly.

The preview shows the effective numbers per model and marks a clamped cell.

A level never crosses the line by itself. A user who needs to can opt a single conversation in, if
the admin allows it (§3.11).

### 3.5 Storage

**Admin item.** One item in the managed-models table, `PK = SK = SYSTEM#COMPACTION`,
exactly like `SYSTEM#TASK_MODELS`. The catalog scan filters `begins_with(PK, "MODEL#")`, so
the item never appears as a model. Every process that resolves a model already reads this
table, so there's no new table, index or IAM statement.

```
PK = SK = SYSTEM#COMPACTION
defaultLevel: "standard"
userChoiceEnabled: true
allowedLevels: ["sooner", "standard", "later"]
levels?: { sooner?: {ceilingRatio?, ceilingCapTokens?}, standard?: {...}, later?: {...} }
shared?: { floorRatio?, hardCeilingRatio?, hardCeilingMultiplier?, protectedTurns? }
version, updatedAt, updatedBy
```

Every write records an admin audit entry with the old and new values.

**User item.** Its own item on the user-settings table, beside `SETTINGS` and `NOTIFY_PREFS`.
It is never a field on `SETTINGS`: the turn path reads that item before every first token
(CLAUDE.md invariant).

```
PK = USER#{userId}   SK = COMPACTION_PREFS
level: "sooner" | "standard" | "later"
version, updatedAt
```

No item means "use the admin default". **Choosing the admin default deletes the item**
rather than writing it. That way a user who picks `standard` follows the admin if the default
later changes. If the item were kept, that user would be pinned to `standard`.

### 3.6 Reading it on the Runtime

Shared code lives in `apis/shared/compaction_settings/`, because app-api and the Runtime both
call it, and `agents/` must not import from `app_api`. It contains:

- `models.py`: pydantic models for both items, the level table and the validation rules.
  Stdlib and pydantic only.
- `repository.py`: reads and writes, with `boto3` in a worker thread.
- `resolve.py`: `resolve_compaction_config(base, *, user_level) -> ResolvedCompaction`, which
  returns `base` itself or a **new** `CompactionConfig` (never a mutation of `base`) plus the
  effective `level` and `level_source` (`builtin` | `admin` | `user`). It never raises: any read
  failure resolves to `base`. The caller passes the user's saved level, and `None` for an
  unattended run.
- `user_prefs.py` (PR-4): the user item's reads and writes, and the cached read the Runtime uses.

Caching:

- The admin item goes through `config_cache` (60 s TTL, single flight), like task models.
- The user item goes through a per-process LRU keyed by user id, with a 60 s TTL. An app-api
  write invalidates its own process. The Runtime picks up the change within the TTL. A level
  change in the middle of a conversation takes effect within a minute, which is fine for a
  setting like this. When the read fails, the turn keeps the level the user's last turn ran on
  (from the `policy` snapshot): the default could park a cut that `later` was chosen to avoid.

**Where the Runtime reads it.** `TurnBasedSessionManager.update_after_turn` calls
`resolve_compaction_config(self.compaction_config, user_level=…)` at the top of every turn's
decision and passes the result to `CompactionPolicy.resolve`, then `over_fixed_prefix`, then
`under_long_context` (which needs the row's `longContextThresholdTokens` and `standard`'s policy). `self.compaction_config` stays
the env-built base and is never overwritten, so a second agent serving the same session
can't hold a stale copy (I5). Reading here adds **zero to the first token**: it runs after the
turn's last model call, on a warm cache it's an in-memory lookup, and a cold read is one
`GetItem` before the `compaction` frame.

The resolved `protected_turns` and the shared numbers flow through the same object. Two other
places in the manager need them, both before the first token, so both read the persisted snapshot:
`_offload_ceiling` already did, and `_maybe_advance_truncation_anchor` (at a restore) takes
`protectedTurns` from it. The snapshot carries `protectedTurns` only when the admin changed it.
In legacy mode the snapshot has no `level`, because levels have no effect there.

**The document budget (the one reader before the first token).** `routes._chat_ceiling`
sizes the attachment `document_budget` before the first token. It must not gain an awaited
read: `test_turn_path_io_inventory.py` would fail, and rightly so. The plan:

1. `update_after_turn` already writes the turn's resolved thresholds to `compaction.policy`
   every turn. Add `level` and `levelSource` there.
2. `_chat_ceiling` takes the **level** from that snapshot and resolves the ceiling again for this
   turn's model. The session row is already in hand: `load_session_meta` reads it whole at the
   head of the request (checked 2026-12-28), so this adds no session read. It must **not** reuse
   the snapshot's `ceiling`: that number is the previous turn's model's, so it is wrong after a
   model switch, and it may include the raise over a large tool prefix, which today's document
   budget does not.
3. The admin item is taken from `config_cache` **only if it is already there** (`config_cache.peek`,
   through `peek_compaction_config`). With it, a level the user chose is checked against it again and
   any other conversation follows its default. On a cold cache the turn takes the snapshot's level at
   the deployment's own numbers and never waits; `update_after_turn` fills the cache after the turn.
   The §3.4 clamp applies here too, from the catalog row the turn already resolved.
4. A new conversation's first turn has no snapshot, so it budgets documents at the admin default, or at `standard` when the item isn't cached yet.
   From the second turn on it budgets at the user's level. A user on `sooner` with a large
   document on turn one gets the document inline at the default budget and then a cut at
   the next turn's end. That's the same behaviour a 100k document gets today.

No awaited call is added before the first token.

### 3.7 Prompt cache and cost

- **Nothing reaches the cacheable prefix.** The level changes when a cut happens, never what
  the system prompt, `toolConfig` or restored history contain between cuts. No spec digest
  moves, and `measure_tool_spec_tokens.py` doesn't apply.
- **A level change in the middle of a conversation is one explained rewrite at most.** Moving
  to `sooner` can put a conversation over its new ceiling. The cut is computed post-turn and
  parked under paid-when-free (parent spec §3.5), so it lands when the cache has expired or
  the hard ceiling forces it. That rewrite is already attributed as `compactionRewrite` on the
  `C#` row. Moving to `later` re-arms nothing and only stops a future cut.
- **The cost direction is honest in the UI.** `sooner` means more summary side calls and more
  floor rewrites, but smaller reads on every turn. `later` means fewer cuts, but every warm
  turn re-reads a larger prefix at 0.1× input, and every cache miss re-writes it at 1.25×.
  The parent spec's measurements say deeper and rarer cuts win at a fixed floor ratio. The
  user copy says "can cost more per message", not "costs more".
- **Quota.** A user's level spends their own quota. The settings page links to Usage. No
  quota rules change.

### 3.8 Observability

- `compaction.policy` gains `level` and `levelSource`. The admin session profile already
  shows the snapshot, so a cut can be explained as "on `later`, set by the user".
- `C#` rows carry `compactionLevel` (short string, only while the flag is on), so the
  release ledger splits cost per turn by level and model (`LEDGER#LEVEL`, `release-ledger.md` §5.2). A summary
  call carries the level and the conversation's model (`turnModelId`), so its cost lands on the level that caused it. Read the mix shift before any delta
  (CLAUDE.md, release ledger): a release where many users move to `later` will look like a
  cost regression.
- `diagnoses.over_compaction_threshold` judges against the session's own persisted
  `policy.ceiling` instead of the env threshold, and falls back to the env threshold for
  rows written before snapshots.
- EMF: `CompactionLevelResolved` with a `level` / `source` dimension, sampled once per cut,
  not per turn.

### 3.9 Routes

| Route | Auth | Purpose |
|---|---|---|
| `GET /admin/compaction` | `require_admin` + `admin.models` | the item, defaults filled in, plus each level's numbers per catalog model (preview) |
| `PUT /admin/compaction` | same | full replace with `version` (409 on conflict), validated per §3.2 |
| `DELETE /admin/compaction/overrides?version=` | same | reset the advanced numbers |
| `GET /compaction-preferences` | `get_current_user_from_session` | effective level, its source, the saved level, allowed levels, and each level's numbers per model the user may chat with |
| `PUT /compaction-preferences` | same | `{level, version}`; picking the admin default deletes the item. 403 when users can't choose or the level isn't offered, 409 on a stale `version` |
| `PUT` / `DELETE /sessions/{id}/long-context` | same | `{modelId}`; one conversation's opt-in to long context (§3.11) |

While the flag is off, all of these return 404 **after** authentication (feedback: flag-gated
routes check auth first). The TUI and iOS app need nothing: the settings follow the user, so
they apply on every surface. Neither client sees a new SSE event. The `compaction` event
gains two optional fields, `level` and `levelSource`, which every client must ignore if
unknown.

### 3.10 Frontend

- **Settings → Chat preferences:** a three-option radio group with the copy from §3.1, a line
  that says "On {default model}: summarizes after about {N}k tokens", and a disabled state
  that reads "Set by your organization" when users can't choose. The page injects `FEATURES`
  and checks `compactionSettings`.
- **Admin → Models → Compaction tab:** default level, the user-choice toggle, the allowed
  levels, and a collapsed Advanced section with the numbers (an empty field runs the deployment's own, shown as
  its placeholder), and a preview table (rows are enabled catalog models, columns are levels, cells
  show ceiling / floor / hard ceiling, with a clamped cell marked "Kept under the long-prompt price").
  The preview is the saved settings, not the draft: the numbers are resolved on the server only.
- The conversation's compaction divider ("Earlier messages summarized") doesn't change.

### 3.11 Going past the line, one conversation at a time (decided 2026-12-28)

"Later" is a comfort preference, and nobody picking it expects a price jump, so it stays under the
line. Some work does need the whole conversation word for word, though, and quota already bounds
what a user can spend. So a user can opt **one conversation** in, on a model that has a price line,
when an admin allows it.

**Not an account setting.** A standing choice is easy to forget, and it would then raise the price
of every long conversation on those models.

**What it costs.** Past the line the dearer card applies to the whole call, not to the tokens above
it, and to every call while the prompt stays over: 5× on every bucket for Haiku 5.5 past 100,000
tokens, and 2× input and cache with 1.5× output for the OpenAI rows past 272,000. A turn with ten
tool rounds pays it on each one. `CostCalculator.rates_for_call` already meters this.

**A second window per model.** Skipping the §3.4 clamp isn't enough. Both curated families have a
1M window but are catalogued *at* their line, so `maxInputTokens` is what holds them back. Raising
it would move everyone: Haiku at 200,000 puts `standard` at 100k with a 140k hard ceiling, over the
line for users who never asked. The catalog row gains one optional field instead:

- `longContextMaxInputTokens`: the window an opted-in conversation compacts to. It must be above
  both `longContextThresholdTokens` and `maxInputTokens`. A row without it doesn't offer the opt-in.
  The Haiku 5.5 and OpenAI curated rows get 1,000,000. Rows already in a deployment's catalog need
  the edit by hand.

**The numbers.** The levels' caps would make the opt-in do nothing on the OpenAI rows (`standard`
stops at 100k whatever the window), so it has its own trigger:

```
window  = longContextMaxInputTokens
ratio   = max(level's ratio, 0.5)
cap     = max(level's cap, admin's longContext.ceilingCapTokens, default 300,000)
```

On a 1M window that is 300k / 75k / 450k (ceiling / floor / hard ceiling). `over_fixed_prefix`
still applies and `under_long_context` is skipped. The cap clears both curated lines (100k and 272k);
the 400,000 first proposed costs 16% to 61% more per turn than 300,000 (§6.2). The preview marks a row where the result still never reaches the line,
and that model doesn't offer the opt-in.

**What an admin sets**, on the same item and tab, separate from "Let users choose":

```
longContext?: { userOptInEnabled: false, ceilingCapTokens?: 100,000–500,000 }
```

**Off by default**, even with the flag on. Turning it off later sends opted-in conversations back to
their level and keeps their stored choice.

**Storage.** A top-level string set on the session row, `longContextModelIds`, holding the effective
model ids the user agreed to. Three properties follow from that shape:

- **The consent names a price, so it is per model.** Someone who accepted 2× on an OpenAI model has
  not accepted 5× on Haiku. After a model switch the conversation runs on its level until the user
  opts in there too. The first call after the switch still carries the full history, as it does today.
- **It isn't a field of `preferences`.** `fork_service` copies `preferences` whole, and a fork is a
  new conversation that nobody opted in. The metadata `PUT` also rewrites that map.
- **It isn't in the `compaction` map**, which the Runtime saves whole every turn and would clobber.

**Routes.** `PUT` and `DELETE /sessions/{id}/long-context` with `{modelId}`, on the session cookie
dependency, 404 after auth while the flag is off or for a session the user doesn't own. `PUT` answers
403 while the admin switch is off and 409 when the model has no `longContextMaxInputTokens`. Both
take the session's single-flight lease, as rewind does, and answer 409 while a turn is streaming.
`GET /sessions/{id}/metadata` returns the set, plus whether the current model offers the opt-in, its
line and its multipliers.

`PUT` also **clears a parked cut** (`pendingCheckpoint`, `pendingSummary`, `pendingHardCeiling`,
`pendingSince`) in the same write. A cut computed at the level's ceiling would otherwise land on the
next cold turn and remove the very messages the user asked to keep. What an earlier cut already
summarized doesn't come back.

**Reading it.** `update_after_turn` already re-reads the session row every turn
(`_adopt_persisted_compaction_state`), so the set comes with it: no extra read and nothing before the
first token. It is used for that turn and never held on the manager. **When the row, the catalog or
the admin item can't be read, that turn makes no cut decision for a conversation that is, or might
be, opted in.** Falling back to the level would park a cut that can't be undone because of one failed
read; waiting a turn costs one turn. Every other conversation keeps the §3.3 fallback.

**What doesn't change.**

- Attachments keep the level's document budget. The opt-in keeps conversation; it doesn't put larger
  files in the prompt, and `_chat_ceiling` needs nothing new.
- The metadata event's `contextWindow` becomes the window the conversation really compacts to, so the
  meter and the cut agree. No new SSE event or request field.
- Unattended runs never use it: a headless session has nobody to accept the price. In a Shared
  Project it works as in any conversation, on the member's own quota.
- The TUI and the iOS app follow the stored choice and have no control of their own at first.

**Opting out** takes effect after the next turn: that turn runs at full length, a cut is parked at
its end, and the hard ceiling applies it at the head of the turn after. The control says so.
A cut already parked while opted in (past 300k) carries the opt-in's 450k `pendingHardCeiling`, so
each turn lowers a parked cut's ceiling to the policy in force, and never raises it. Without that, the
conversation stayed at full length and price until a cold gap (seen on dev, 2026-12-30). An admin
turning the switch off, or a user picking an earlier level, lands the same way.

**The control** lives in the context meter, which already names the line ("Prompts over 100K tokens
are billed at this model's higher long-context rates"). It adds **Keep more of this conversation**,
which opens a confirmation:

> On Claude Haiku 5.5, messages cost 5 times as much while this conversation is over 100k tokens.
> This counts toward your monthly limit. It applies only to this conversation and this model.

The multipliers come from the catalog row, never from copy. When input and output differ, both are
shown. Once on, the meter says so for as long as it lasts, with **Turn off** beside it.

**The control as built (PR-7).** `app-long-context-control`, inside the meter's open panel:

- It reads `GET /sessions/{id}/metadata` when the panel opens and when a response finishes, only on a
  model with a price line, so a user who never opens the meter costs no request.
- It shows nothing when the choice isn't `offered` (a stored choice the admin no longer allows isn't
  in force, so it isn't shown as on), when the catalog row lacks the line or a multiplier, or on a
  pinned meter (a preview session).
- It names the model of the latest response, which may not be the one now picked for the next message.
- "This counts toward your monthly limit" is left out for a user known to have none.
- The admin switch shows the cap beside it, not among the advanced numbers, and "Reset" leaves it alone.

**Observability.** `compaction.policy` and the `C#` row carry `longContextOptIn: true` when it was in
force, only then. The ledger can then tell chosen long-context spend from a conversation that crossed
because of a large tool prefix: `LEDGER#LEVEL` groups those rows under `long_context` instead of the
level, because the level's trigger isn't the one they ran on.

**As built (PR-6).** Details that aren't obvious from the design:

- `PUT` refuses in this order: 404, 503 when the settings can't be read, 403 for the admin switch,
  409 when the model doesn't offer it (no window, the trigger would never reach the line, no access
  to the model, or an unattended session), 409 while a turn is streaming. `DELETE` needs neither the
  switch nor the offer, so a user can always turn it off. It answers 404 and 409 like `PUT`.
- `PUT` also re-arms the trigger. A cleared cut that left it disarmed would hold the next one back to
  the hard ceiling.
- A retired model id is stored as the model that runs, since that is the price the user was shown.
- `PUT /admin/compaction` without `longContext` keeps the stored choice, so a page loaded before the
  field existed can't turn it off. "Reset overrides" keeps it too.
- The full-row session write drops the set, so a stale copy of the row can't restore a choice the user
  took back, and a fork or a share import can't carry one.
- The catalog field is validated on the merged row, and `0` clears it (the update path drops nulls).
- An unread row changes nothing for a conversation when the admin has the switch off, or on a model
  with no long window: those keep the §3.3 fallback.

Two small limits, both accepted. At the head of the first turn after opting in, the document offload
still uses the hard ceiling the last turn stored, which is the level's. And clearing a parked cut
doesn't take its turns back out of `totalSummarizedTurns`; a rewind doesn't either.

## 4. Feature flag

New and in development: **off by default**. Turning it on is a capability a deployment may
reasonably not want, because it widens what users can do and changes spend, so once
finished it stays a **feature switch**, not a rollout switch.

| Side | Where |
|---|---|
| Backend | `compaction_settings_enabled()` in `apis/shared/feature_flags.py` reads `COMPACTION_SETTINGS_ENABLED`; only `"true"` enables (and `""` is off) |
| app-api | env from CDK `config.ts`, from GitHub variable `CDK_COMPACTION_SETTINGS_ENABLED` via `platform.yml` |
| Runtime | written **only while on** (2,560-byte budget); while off, `resolve_compaction_config` returns `base` without a read |
| SPA | `features.compactionSettings`: `false` in `environment.ts` and `environment.production.ts`, `true` in `environment.development.ts` (dev's backend is on since 2026-12-29) |

PR-1 adds the one-line entry to CLAUDE.md's flag list and a row to the docs-site page. At
promotion, follow the "keep writing `true` for one release" rule (#2569).

**Flag off is today.** No reads happen and no fields are written. The snapshot shape is the
current one, and the `C#` rows are unchanged.

## 5. Invariants and the tests that pin them

| # | Invariant | Test |
|---|---|---|
| S1 | No admin item and no user item give the same `CompactionPolicy` as flag off, for every catalog window plus `None`, legacy mode included | `tests/shared/test_compaction_settings.py`, parametrized over windows 100k / 200k / 272k / 1M / unknown and the env overrides the eval cases use |
| S2 | `standard`'s numbers come from env / `Defaults`; setting `AGENTCORE_MEMORY_COMPACTION_CEILING_CAP_TOKENS=200000` moves `standard` and leaves the others alone (unless that would break the level order) | same file |
| S3 | `self.compaction_config` is never mutated; two agents on one `(session, user)` resolve the same policy after a level change | extend `test_compaction_deferred_apply.py` with a two-manager case |
| S4 | No new awaited call before the first token | `test_turn_path_io_inventory.py` unchanged (no regenerate) |
| S5 | A disallowed or invalid saved level falls back to the admin default, and an invalid admin item falls back to env, never raising | same file |
| S6 | Raised levels never cross `longContextThresholdTokens` without an opt-in (§3.11); `standard` is never clamped | same file, Haiku 5.5 and OpenAI rows |
| S7 | A level change mid-conversation parks the cut under paid-when-free and attributes the rewrite to `compactionRewrite` | session-manager test plus one dev recipe (§7) |
| S8 | Routes 404 after auth while off; user routes use the session cookie dependency | route tests |
| S9 | Without an opt-in, `longContextMaxInputTokens` changes nothing: every level gives the same policy with and without it | `test_compaction_settings.py` (`TestLongContext`), Haiku 5.5 and OpenAI rows |
| S10 | The opt-in holds only for the model it names, only while the admin allows it, and never on a headless session | `test_session_long_context.py` and `test_long_context_opt_in.py` |
| S11 | A fork, a share import and a new conversation start without it | `test_session_long_context.py`: the fork itself, and the row write that forks, share imports and new conversations share |
| S12 | Opting in clears a parked cut, and is refused while a turn is streaming | `test_session_long_context.py` |
| S13 | A failed read on an opted-in conversation parks no cut | `test_long_context_opt_in.py` |

## 6. PR breakdown

1. **PR-1 (built) — shared models, repository, resolver, flag, admin routes.** `apis/shared/compaction_settings/`,
   the flag on app-api and the Runtime plus CDK and `platform.yml`, `CompactionPolicy.under_long_context`, `GET/PUT/DELETE /admin/compaction`,
   the audit entries, the CLAUDE.md flag line and the docs-site row. The Runtime doesn't read anything
   yet. Tests S1, S2, S5, S6, S8.
2. **PR-2 (built) — Runtime wiring.** `update_after_turn` resolves per turn, the snapshot gains `level` and
   `levelSource`, the `compaction` SSE gets its optional fields, `_chat_ceiling` follows §3.6
   (with the non-loading `config_cache` peek), and `C#` rows get `compactionLevel`. Tests S3, S4, S7. Run the
   `/smoke-regression` pass, because this touches the turn path tail.
3. **PR-3 (built) — admin UI.** The Compaction tab with the preview table.
4. **PR-4 (built) — user setting.** `COMPACTION_PREFS`, read in `update_after_turn` (never for a headless
   session, §3.3), `/compaction-preferences`, and the Chat preferences
   control with the per-model preview.
5. **PR-5 (built) — observability and tuning.** The ledger split by level (`LEDGER#LEVEL`), diagnoses reading the
   snapshot, the EMF metric, and the measurements that settled the §3.1 numbers and the §3.11 cap (§6.2).
6. **PR-6 (built) — long-context opt-in, backend.** Needs PR-2. The catalog field and its admin form input,
   the curated rows, the admin switch and cap, the session attribute and routes, and the Runtime read.
   Tests S9–S13, S4 again, and a `/smoke-regression` pass.
7. **PR-7 (built) — long-context opt-in, SPA.** The meter control and confirmation, and the switch on the
   Compaction tab from PR-3.

PR-1 to PR-5 can be promoted without PR-6 and PR-7: the admin switch is off until someone turns it on.

### 6.1 First quality and cost comparison (2026-12-29)

`backend/scripts/compaction_quality_harness.py` replays synthetic conversations through the production
compaction code at each level, then asks about facts planted along the way. Summaries were written by
Haiku 5.5 at low effort, dev's assignment. The pace is the worst case: ten idle minutes before every turn.
Answers that differ only by a leading "the" or "Room", or a trailing "pages", count as correct on every arm.

| Recall | No compaction | Sooner | Standard | Later |
|---|---|---|---|---|
| Haiku 5.5, 18/22/25 turns, 3 answers each | 324/324 | 320/324 | 322/324 | 318/324 |
| Sonnet 5.5, 70/90/110 turns, 1 answer each | not run | 52/54 | 53/54 | 50/54 |

No level differs from `standard` beyond chance (paired exact McNemar, p at least 0.28). Against no
compaction, `later` on Haiku is the only one that does: 6 losses, 0 wins, p = 0.03. The strict grade, exact
wording required, is lower on every arm (Haiku: 301, 297, 302, 292; Sonnet: 50, 50, 47) and there `later` trails
`standard` on Haiku at p = 0.04, uncorrected for the number of comparisons.

**`later` is not safer.** Most of its real misses are identifiers in an old tool result: a restore after an idle gap
shortens old tool results, and with no cut yet there is no summary holding what was dropped.

Input-side model cost per turn against `standard`, computed from the same replays at one model call per turn
(no output, summary calls or tool rounds; 6 Haiku and 2 Sonnet conversations per length):

| | Sooner | Later |
|---|---|---|
| Haiku 5.5, messages back to back | **7% to 19% more** | 5% less to the same |
| Haiku 5.5, long pauses | 27% to 32% less | 0% to 11% more |
| Sonnet 5.5, messages back to back | 26% to 29% less | 1% to 24% more |
| Sonnet 5.5, long pauses | 37% to 39% less | 56% to 62% more |

These figures are for `sooner` at its first ratio, 0.25. On a 100k window that cuts every four or so turns, and
each cut re-writes the cached history. §6.2 is why the ratio is now 0.4.

### 6.2 Settling the numbers (2026-12-30)

The same replay, no model calls, varying only the trigger. Input-side cost per turn against today's `standard`,
for one and three model calls per turn. Output and summary calls aren't priced.

| Haiku 5.5, 100k window | Trigger 25k | **Trigger 40k** |
|---|---|---|
| 18 turns, back to back (4 conversations) | +14% / −4% | 0% / 0% |
| 25 turns, back to back (10) | +5% / −12% | −1% / −3% |
| 40 turns, back to back (3) | −9% / −23% | −2% / −8% |
| Long pauses, all three lengths | −30% to −34% | −12% to −20% |

- **`sooner` takes ratio 0.4.** It is the lowest trigger tried that never cost more than `standard` beyond noise.
  30k and 35k were 14% to 19% dearer in the short fast conversations. It gives up about half of the saving on
  long pauses. Wider windows still stop at the 50,000 cap, so nothing changes there.
- **`later` stays at 0.6 / 200,000.** On a 1M window (Sonnet 5.5, 2 conversations of 70 turns) it costs 2% to 16%
  more back to back and 61% more after long pauses. 150,000 costs 7% to 18% and 30% more. Someone who picks
  `later` is asking for the longer history, and an admin can lower the cap.
- **The §3.11 cap is 300,000.** One 260-turn conversation per model, long-prompt rates applied, against a 100k trigger:

| Trigger | Haiku 5.5 (line 100k, 5×) | OpenAI rows (line 272k, 2×) |
|---|---|---|
| 200k | 2× back to back, 7× with pauses | 1.7× to 2×, 1.8× with pauses |
| **300k** | 2.6× to 2.8×, 10× with pauses | 3.1× to 3.8×, 3× with pauses |
| 400k | 3× to 3.3×, 13× with pauses | 3.9× to 4.8×, 4.8× with pauses |

  200k never reaches the OpenAI line. Recall past 200k wasn't measured, so no quality claim rests on this.

**Document questions on dev, Haiku 5.5.** The four `attachment_delivery` cases that ask about a PDF again after it
has left the protected turns (30k and 80k tokens, back to back and after a 5.5-minute pause), three samples each,
with the eval user's saved level set to each value in turn:

| | Sooner (at the old 25k trigger) | Standard | Later |
|---|---|---|---|
| Right answer | 12/12 | 12/12 | 12/12 |
| Cost | $1.65 | $1.69 | $1.64 |

$4.98 in all, against the harness's $0.52 estimate: it doesn't price the document or Haiku's 5× long-prompt rate.
Every sample compacted, and the model re-read the file with `document_read`. The `idle_return_recall` cases weren't
run: at 7k to 9k tokens they never reach any level's trigger, so they can't tell the levels apart.

## 7. Dev validation recipes

- **Parity:** turn the flag on in dev with no items. A session's `C#` rows and `compaction.policy`
  over a 10-turn conversation match a flag-off session on the same model, except for the new
  `level: "standard"`, `levelSource: "builtin"` fields.
- **User level:** set `later` in Settings, then run a long Sonnet 5.5 conversation past 100k. No
  cut happens until about 200k (its catalog window is 1M), and the snapshot shows `levelSource: "user"`.
- **Mid-conversation change:** at about 80k on `standard`, switch to `sooner`. The next turn's end
  parks a cut (`pendingCheckpoint`). It applies when the cache gap passes 300 s or the input hits
  75k. The applying `C#` row carries `compactionRewrite`, and `cacheStatus` explains itself.
- **Admin lock:** turn off "Let users choose". Within 60 s the user's next turn resolves to the
  admin default, and the Settings control shows "Set by your organization".
- **Haiku 5.5:** pick `later`. The preview reads 60k / 15k / 70k, and on a conversation with a
  normal tool set no turn's input passes 100,000 tokens.
- **Long-context opt-in:** set **Long-context window** to 1,000,000 on the Haiku 5.5 row, allow the opt-in as admin, take a Haiku 5.5 conversation to about 55k so a cut is
  parked, then opt in. The parked cut is gone, the conversation passes 100k with no cut, and its `C#`
  rows price at 5× with `longContextOptIn`. Fork it: the fork compacts at its level. Switch to
  Sonnet 5.5 and back: the choice still holds on Haiku. Turn it off: one more full turn, then the cut.

## 8. Non-goals

- Turning compaction off, for a user or for the deployment, from the UI. `COMPACTION_ENABLED`
  stays deploy-time.
- Per-conversation or per-Agent levels. The user item is per user. An Agent Designer field is a
  possible later extension (§9). The one per-conversation choice is the long-context opt-in (§3.11).
- An account-wide long-context opt-in (§3.11).
- A "Compact now" button.
- Exposing the summary budget, the summary model (Task models owns that) or the cache TTL.
- Changing the parent spec's floor-seeking cut, hysteresis or paid-when-free rules.

## 9. Decisions and deferrals (2026-12-28)

Decided:

- **Unattended runs** use the admin default (§3.3).
- **Shared Projects:** the level of the member running the conversation (§3.3).
- **`standard` and the long-context line:** no clamp needed on the curated rows (§3.4).
- **Crossing the line:** a per-conversation, per-model opt-in that an admin must allow. `later` stays
  under the line (§3.11).

Deferred, neither blocks a PR here:

1. **Per-role or per-quota-tier defaults** (students on `sooner`, faculty on `standard`). It would
   make the admin default a map keyed by tier. Wait for an admin to ask.
2. **Agent-level override:** an Agent built for long-document review might want `later` whoever
   runs it. It would slot in between the user level and the admin default, bounded by the allowed
   levels.

Settled in PR-5 (§6.2): `sooner` at 0.4 / 50,000, `later` unchanged at 0.6 / 200,000, the opt-in's cap at 300,000.
