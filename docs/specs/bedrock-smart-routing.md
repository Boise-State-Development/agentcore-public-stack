# Bedrock smart routing ("Auto router") as a catalog model

**Status:** Design. Nothing here is built. Blocked on access to the AWS gated preview, and on the spike in §8, which must answer the open question in §1 first.
**Author:** Phil Merrell (with Claude Code)
**Date:** 2026-12-19
**Targets:** `develop`
**Flag (proposed):** `MODEL_ROUTERS_ENABLED`, in development (only `"true"` enables), app-api and Runtime; SPA `features.modelRouters`.
**Refs:** `docs/specs/model-fallback-profiles.md` (the served-model ledger, the stickiness rule and the `requested ≠ served` cost-row rule this design reuses); `apis/shared/rbac/model_access.py` (the one access predicate); `apis/shared/costs/calculator.py` (`rates_for_call`); `apis/shared/sessions/metadata.py` (`modelSwitched` stamping); `docs/specs/turn-path-ttft.md`.

## 0. What AWS has published (as of 2026-12-18)

Bedrock **smart routing** was announced on 2026-12-01 with Bedrock Gateway, both in gated preview. AWS's own pages say:

- An admin creates a router in the console and chooses its candidate models from **one model family**. Anthropic and OpenAI families only during the preview.
- A caller swaps a model id for the router id, and "existing code, tools, and settings stay the same".
- Routing happens **per request**. It weighs how complex the request is, each model's strengths, the customer's cost and quality goals, and "your cache state".
- **Shadow mode** runs the router on live traffic while the app keeps its current model, and reports which model it would have picked, why, and the projected savings.
- If a candidate is unavailable, traffic fails over to another one.
- AWS's own early results: 40–50% lower cost than always using the family's top model. That is their claim, not our measurement.

**Not stated anywhere:** the router id or ARN format; which APIs accept it (Converse, ConverseStream, Responses, Mantle); how a response names the model that answered; pricing; regions; whether `us.`/`global.` profiles can be candidates; CloudFormation support; and how tool use, streaming, `cachePoint` blocks and extended thinking behave. The 2024 Intelligent Prompt Routing reported the chosen model in `trace.promptRouter.invokedModelId`. The new feature may or may not do the same.

Sources: the AWS What's New post, the smart routing and Gateway product pages, and the aboutamazon.com announcement, all of December 2026.

## 1. The open question: does a conversation stay on one model?

> Once a conversation has started and the router has picked a model, does it keep using that model, so the conversation benefits from prompt caching?

**AWS doesn't say.** Two of its statements point in opposite directions:

- Routing is **per request**. In our agent loop a "request" is each model call, and a turn with three tool rounds makes four. Nothing promises that call 2 goes where call 1 went.
- Routing weighs **"your cache state"**. That suggests the router knows a prefix is warm on one candidate and leans toward it. It doesn't say how strongly, which cache TTL it assumes, or whether a warm prefix ever overrides a big difference in complexity.

**Why it matters here.** Each model has its own cache. A switch re-writes the whole prefix (tools + system + restored history, 30k–150k tokens) on the new model at 1.25× that model's input rate. That is 2× at the 1h TTL, against a read at 0.1×. For a conversation that alternates between two candidates:

```
cost of one switch   ≈ P × 1.25 × rate(new model)
cost of staying      ≈ P × 0.10 × rate(current model)       (per call, cache read)
```

When the two candidates are priced alike, one switch costs about 12× a warm read. A router that saves 50% on output and new input, then flips models twice a conversation, can end up costing more than not routing at all, while the per-call figures still look cheap. Our telemetry would book each flip as a `modelSwitched` miss that the user never asked for (§6).

There's a correctness risk as well as a cost one. Claude's signed thinking blocks are tied to the model that wrote them. Replaying a block signed by one model to another mid-conversation may be refused, or billed differently (replayed reasoning is already billed per model, and compaction prices it by signature). This needs an answer whatever the cache behaviour turns out to be.

**So the design must not depend on AWS's answer.** §3 gives us a guarantee of our own, and the spike (§8) tells us whether the router would have honoured it anyway.

## 2. Shape: a router is a catalog row that points at other rows

A router is a `ManagedModel` row with:

| Field | Meaning |
|---|---|
| `modelId` | the router id or ARN, as AWS gives it |
| `kind: "router"` | new; absent means a plain model, as today |
| `routerCandidateModelIds` | the router's candidates, as configured in AWS. Each one must have an **enabled** catalog row of its own |
| pricing fields | **empty**. A call is always priced from the row of the model that answered (§5) |
| `maxInputTokens`, modalities, params | **derived** from the candidates on write: the smallest window, the input types every candidate accepts, and only params every candidate takes (Claude 5.x refuses `temperature`, for example). Re-derived when a candidate row changes |

The admin's write path refuses a router row in these cases:

- a candidate has no row, or is disabled
- a candidate is itself a router
- the candidates span more than one provider family
- the flag is off

This is the "a row points at another row" pattern that `retirement.py` and the fallback-profile spec already use.

The router itself is created in the AWS console, because AWS hasn't said whether CloudFormation can create one. So CDK creates nothing. A deployment opts in by being admitted to the preview, creating a router, and adding the row. Two IAM changes, both still to be confirmed (§8):

- the Runtime role must be allowed to invoke the router id
- if §3's pin calls candidates directly, the role must also be allowed to invoke each candidate. It already can for any candidate that's in the catalog today.

## 3. Proposed answer to §1: route when the cache is cold, pin while it's warm

**Recommended policy:** send the router id only when the prefix is cold on every candidate anyway. Otherwise call the model that answered last, directly.

A conversation's cache is cold at these points:

1. its first model call
2. the first call after a gap of at least the cache TTL (5 min for the message tail; the static prefix may hold a 1h TTL, see the fallback spec §5.3)
3. the first call after a compaction or document re-write. That call re-writes the history anyway: `compactionRewrite` / `documentRewrite` on its `C#` row
4. the first call after the user picks a different model, or an `@`-mention runs the turn on another Agent

At those points, switching costs nothing extra, because a write happens whichever model answers. Everywhere else, switching is pure waste. This is the same argument as `model-fallback-profiles.md` §5.2: "flipping back after an idle gap of at least the cache TTL is free".

**How it works.** It reuses the fallback spec's machinery rather than copying it:

- A stream wrapper, `with_router_pin(model, …)` in `apis/shared/models/`, patches the instance's `stream`, exactly like `with_fallback`. The agent's configured model id stays the router id, so the agent cache key never changes. The wrapper decides per call whether to stream to the router or to the pinned candidate. It builds each candidate's `BedrockModel` lazily from the router's `ModelConfig`, with `dataclasses.replace(model_id=…)`.
- The pin is `(user_id, session_id, router_id) → (served_model_id, last_call_at)`. It sits in a module-level LRU, never on the agent: one session can be served by more than one agent. The key is the conversation owner key, never the session id alone.
- The served id reaches the coordinator through the fallback spec's `ServedModelLedger` in `invocation_state` (§4.4 there), which stamps it on each call's `per_message_metadata`.
- **Losing the pin when the process changes.** A V2 microVM can be replaced while the cache is still warm, for example by a deploy or a crash. A lost pin then means one unnecessary re-route. If the turn path already has the session's last served model and its timestamp from a read it does anyway (`lastModel` on the session row; to confirm in `_prepare_session_state`), seed the pin from it. If it doesn't, accept the occasional re-route. **No new awaited I/O before the first token** (the TTFT rule, and `test_turn_path_io_inventory.py`).

**What it costs.** We give up re-routing inside a warm conversation. A conversation that starts with a hard question stays on the big model through the easy follow-ups until the cache goes cold. That's acceptable to start with: the savings AWS describes come mostly from conversations that are easy from the start. Whether a deliberate mid-conversation downgrade pays for its re-write is measurable later (§9, phase 2).

**Alternatives:**

| Policy | Cache | Routing benefit | Risk |
|---|---|---|---|
| **A. Router on every call** | Whatever AWS does. Unknown | Full | Unbounded re-writes; thinking-signature errors on a switch |
| **B. Route when cold, pin while warm** (recommended) | Guaranteed by us | Per cold point | We bypass the router on most calls, so failover only covers cold points. A pinned call that hits an outage needs `with_fallback`, or a re-route |
| C. Route once, pin for the whole conversation | Guaranteed | First call only | A conversation idle for a day stays on a model chosen for its first message |

If the spike shows the router already keeps a warm conversation on one model (no `modelSwitched` rows across tool rounds and turns within the TTL), A becomes safe and B costs us part of the benefit for nothing. B's wrapper then becomes a rollout switch that retires. **Decide this from the spike data, not from the docs.**

## 4. Access

There's no second check. `grants_model_access` decides on the router id like any other model, so the router row's `enabled` flag and the roles' `grantedModels` decide who can use it. **Granting the router is the grant for its pinned calls:**

- the admin chose the candidates
- `with_router_pin` calls a candidate only on that router's behalf
- the candidates' own rows need not be granted to the user

This is the fallback spec's §3 rule, "the fallback inherits the primary's grant". A disabled candidate row takes that candidate out of the pin: the wrapper re-routes instead. If AWS's router still picks a disabled candidate, we can't stop it on the router path. The admin page warns about it, and the fix belongs in the AWS router's configuration.

## 5. Pricing and quota

Every call is priced from the catalog row of the model that **served** it, through `CostCalculator.rates_for_call`, so each candidate's long-context rate card still applies. The router row has no rates, so a call priced from the router row would price to `None` and fire `UnmeteredModelCall`. That's correct: it means we failed to find out which model served.

If a router call's response doesn't say which model served it, price it at the **most expensive candidate** and stamp `routerServedUnknown: true` on the `C#` row. Never price it at zero. A user is charged against quota at most what the top model would have cost, which is the bill they'd have had without the router.

If AWS charges for the router itself, the router row gains a per-call or per-token surcharge field and `rates_for_call` adds it. The fields can't be designed until AWS publishes the pricing.

## 6. Cost rows and readouts

Following `model-fallback-profiles.md` §5.4:

- `modelInfo.modelId` on the `C#` row is the **served** id, so pricing, `cacheStatus` and the per-model readouts read real models.
- A new field, `routedVia`, holds the router id.
- `modelSwitched` compares **requested** ids (`routedVia ?? modelId`). When the requested ids match and the served ids differ, the row gets **`routerSwitched: true`**, not `modelSwitched`. It's still waste and stays in `wastedUsd`. The flag names the cause.
- Consumers gain a disjoint bucket, as they did for `agentSwitched` and `fallbackSwitched`:
  - `routerSwitchMissCount` / `routerSwitchUsd` in `admin/costs/service.py`
  - `RouterSwitchMiss` in `emf.py`
  - `ledger_rollups.py`
  - `"router switched"` in `evals/calls.py`
  - the `content_policy.py` allowlists
- Under policy B, `routerSwitched` should appear only on cold-point calls, whose re-write is explained already. **A `routerSwitched` row on a warm call is a bug in the pin.** That's the release-readout check for this feature.

## 7. Turn path, UI and clients

- **Time to first token:** our side adds no I/O. The wrapper's choice reads an in-memory LRU. The router's own decision time is upstream of us and shows up in the release ledger's TTFT figures, so the readout should compare router conversations with the same family's top model.
- **SPA:** the picker lists the router row like any model, labelled e.g. "Auto (Claude)". Each assistant message shows which model answered. The per-message model info the SPA already receives gains an optional `servedModelId`; to be checked against the current `metadata` payload in PR-2. A served model shown live persists on the message, so a reload shows the same thing.
- **TUI and iOS:** an added optional field is harmless to both. Nothing is renamed or reshaped.
- **Agents:** an Agent's `modelConfig` may bind a router row. The Designer's validation already goes through `grants_model_access`.

## 8. The spike (gated preview, dev account)

Run before any PR. Every item here is a fact the docs don't give us.

1. **Router id and APIs.** The id format. Whether `ConverseStream` accepts it with our full request: `toolConfig`, `cachePoint` blocks at `strategy="auto"`, and the thinking dict for 5.x. The same for the Responses/Mantle path for an OpenAI family.
2. **Served-model signal.** Where the served id appears on ConverseStream (a `trace` on the `metadata` event?), and whether Strands' `BedrockModel` passes it through, or whether we need to read it from the raw event.
3. **The §1 question, measured.** Use a 2-candidate Claude router and an 8-turn scripted conversation with tool rounds, alternating easy and hard prompts, and keep every turn inside the 5-minute TTL. On every call, record the served id, `cacheReadInputTokens` and `cacheWriteInputTokens`. Then:
   - Repeat the conversation with a 6-minute gap before turn 5.
   - Repeat it once more through `with_router_pin` (policy B).
   - Price all three runs and the top-model baseline from the `C#` rows, and state the eval cost per run.
4. **Thinking blocks across a switch.** Force a switch (or provoke one in run 3) after a turn with signed thinking, and record whether the next call is refused, and how its reasoning tokens are billed.
5. **Pinned direct calls.** Whether a direct call to a candidate reads the cache the router's call wrote. It should: the same model and the same bytes. If it doesn't, policy B doesn't work as designed.
6. **Shadow mode.** Whether it can run against our dev traffic without code changes, and what it reports. It may answer item 3 for real traffic shapes at no cost to us.
7. **Pricing and IAM.** What the router is billed, the IAM action and resource for invoking it, and whether cross-region profiles can be candidates.

Write the findings into §0 and §1 of this spec, then decide A or B (§3).

## 9. Delivery

- **PR-1 (backend):** the flag; the `kind: "router"` row and its write rules; pricing by served model; `routedVia` / `routerSwitched` / `routerServedUnknown` on `C#` rows and their readers; `with_router_pin` if the spike chooses B. Tests:
  - the pin never re-routes a warm call
  - the pin key is `(user, session)`
  - unknown served model → priced at the top candidate
  - `grants_model_access` on the router id
  - the turn-path I/O inventory stays unchanged
- **PR-2 (SPA):** `features.modelRouters`, the picker label, "answered by" on messages, and the admin row form (candidates picker, derived limits shown read-only).
- **PR-3:** an eval-harness comparison of the router against the family's top model on the standard set (cost and quality per turn), the release readout, and the docs-site page on setting up a router.
- **Phase 2, only with data:** a deliberate re-route inside a warm conversation when the expected savings over the remaining turns beat one re-write at the new model's write rate.

## 10. Open questions

1. **(§1) Does the router keep a warm conversation on one model?** Answered by spike item 3.
2. Are thinking blocks portable across candidates? Spike item 4.
3. Does a pinned direct call read the router call's cache? Spike item 5. Policy B depends on it.
4. Is the router billed on top of the served model?
5. Can a router be used without Bedrock Gateway? AWS presents them as separate features, but none of its pages says so outright.
6. Under policy B, should failover on a pinned call go through `with_fallback`, or re-route through the router, which has its own failover? This depends on the fallback-profiles build order.
