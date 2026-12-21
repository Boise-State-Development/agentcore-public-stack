# Scoping: Bedrock `requestMetadata` on every Converse call

> Scoping note, 2026-12-20. Design only; nothing here is built. Source: strands-agents
> 1.70.0 (harness-sdk #2338, `BedrockModel(request_metadata=...)`), pinned in PR #2903.
> Origin: the Unlocks row in [`strands-1-70-0-readout.md`](strands-1-70-0-readout.md)
> (line 46), review item 5 in [`../reviews/2026-12-18.md`](../reviews/2026-12-18.md) and
> its queue entry in [`../review-queue.md`](../review-queue.md). That review asked for a
> docs check before building. This note is that check.

## Recommendation

**Gate it, and don't build it yet.** The goal was to reconcile the AWS bill against our
`C#` rows per `callKind`, Agent and workflow run, using AWS Cost Categories. Request
metadata can't do that. AWS's own page says request metadata *"is not delivered as an
AWS cost allocation tag and does not appear in AWS Cost Explorer or CUR."* It is kept
in **model invocation logs** and nowhere else. No CDK construct in this repo turns those
logs on (no `ModelInvocationLogging` anywhere under `infrastructure/lib`), so tags sent
today would be dropped.

What to do instead, in order:

1. **Reconcile per model now, with no code.** Cost Categories already splits Bedrock
   spend by model, provider and inference type (the 2026-12-15 announcement). The
   release ledger and `GET /admin/costs` already total `C#` rows per model. Compare one
   week. This is the check that would have caught #642's cache-read pricing bugs, and
   it needs no tags.
2. **Build the tagging only together with a decision to turn on invocation logging**,
   behind one in-development flag. Logging is the real cost and risk here, not the tags:
   see §6.
3. **For per-`callKind` or per-Agent splits inside CUR itself,** AWS points to
   application inference profiles, which carry real cost-allocation tags. That is a
   separate, bigger design (new AWS resources, new model ids), out of scope here.

The prompt-cache contract is not at risk either way (§4). The decision rests on
reachability and on what logging stores.

## 1. What Strands 1.70.0 sends

`BedrockConfig.request_metadata: dict[str, str] | None`. `format_request` adds it as a
top-level request key, next to `serviceTier`:

```python
# strands/models/bedrock.py:820 (1.70.0)
**({"requestMetadata": self.config["request_metadata"]} if self.config.get("request_metadata") else {}),
```

It is a **config** value: it is read from `self.config` on every request, so it applies
to every call that `BedrockModel` instance makes. There is no per-invocation override.
`count_tokens` (line ~1955) copies only `messages`, `system` and `toolConfig` into its
request, so CountTokens calls never carry it.

## 2. Where it would be set

### The agent turn: `to_bedrock_config`

`backend/src/agents/main_agent/core/model_config.py:625`, `ModelConfig.to_bedrock_config()`
builds the kwargs that `AgentFactory._create_bedrock_model` (`agent_factory.py:140`)
passes to `CountTokensBedrockModel`. Adding `config["request_metadata"] = {...}` there
tags every chat turn, a handoff brief (which streams through the agent's own model,
`handoff_brief.py:331`) and any other caller of the agent's model.

`ModelConfig` doesn't know the Agent today. It would need an optional `agent_id` field,
filled in where the turn resolves its agent. The agent cache keys on configuration, and
an `@`-mention to another Agent already builds a separate `Agent`, so a per-Agent value
doesn't merge two cache entries or split one.

**A workflow run id can't go here.** The model instance lives on a cached agent that
serves many runs and sessions. Writing a run id into its config (`update_config`) is the
"session state cached on an agent instance" bug that CLAUDE.md forbids: two concurrent
runs would tag each other's calls. Run-scoped tags belong only on models built for one
run (below).

### The other Bedrock call sites

Most side calls don't go through `BedrockModel` at all. They call boto3 `converse`
directly, so the Strands kwarg doesn't reach them. Each would add `requestMetadata=` to
its own kwargs, ideally through one shared helper in `apis/shared/costs/` next to the
`callKind` constants.

| Call | `callKind` | Call site | How it calls Bedrock | Keys it could carry |
|---|---|---|---|---|
| Chat turn | `chat` | `agent_factory.py:140` | `BedrockModel` via `to_bedrock_config` | `callKind`, `agent`, `deployment` |
| Handoff brief | `handoff_brief` | `handoff_brief.py:331` | the agent's own model | same as the turn. A per-brief `callKind` would need a second model instance, so it would read `chat` unless that changes |
| Session title | `session_title` | `inference_api/chat/service.py:969` | raw `converse` | `callKind`, `deployment` |
| Tool summary | `tool_summary` | `apis/shared/tool_summaries/summarizer.py:233` | raw `converse` | `callKind`, `deployment` |
| Compaction summary | `compaction_summary` | `agents/main_agent/session/compaction_summary.py:264` | raw `converse` | `callKind`, `deployment`, and `agent` if the session manager passes it through |
| Thread sweep | `thread_sweep` | `inference_api/chat/thread_sweep.py:44` | raw `converse` | `callKind`, `deployment` |
| Structured extraction | `document_extract` | `apis/shared/extraction/extractor.py:173` | dedicated `BedrockModel(strict_tools=True)` | `callKind`, `deployment` |
| Workflow prompt step | `workflow_prompt` | `inference_api/chat/workflow_prompt.py:320` | `BedrockModel`, built per model for one invocation | `callKind`, `deployment`, `run` |
| Workflow checklist step | `workflow_checklist` | `apis/shared/extraction/checklist.py:488` | dedicated `BedrockModel` per invocation | `callKind`, `deployment`, `run` |
| api-converse | `api_converse` | `app_api/chat/converse_routes.py:319,617` | raw `converse` / `converse_stream` | `callKind`, `deployment` |
| Document digest | (none) | `apis/shared/files/document_digest.py:319` | raw `converse` | `callKind` (needs a name), `deployment` |
| Memory maintenance planner | (none) | `apis/shared/memory/maintenance/planner.py:329` | raw `converse` | same |

Mantle, OpenAI and Responses models don't get it: AWS says the field is not supported on
the bedrock-mantle endpoint.

`workflow_prompt` and `workflow_checklist` are the only Strands-built models that live
for one run, so they are the only safe place for a `run` key. A brand-new
`BedrockModel` per run already exists there, so this adds nothing to their build.

## 3. Keys: what is allowed

**Never a user id, session id, conversation id, email, project name or any text the
model or user wrote.** The repo is public, other deployments copy it, and invocation logs
can be exported or shared. AWS's own page says to avoid PII in metadata, even though its
own example puts an email address in a value. Allowed keys:

- `callKind`: one of `CALL_KINDS` in `apis/shared/sessions/ledger_rollups.py`. A
  closed set.
- `deployment`: the stack prefix. Already public in every resource name.
- `agent`: the Agent's opaque id, only when the turn runs on a configured Agent. It is
  an id, not the Agent's name, which a user typed.
- `run`: a workflow run id (`uuid4`, or `run-` plus 12 hex chars), only on the two
  per-run models above. It is opaque, but it can be joined to a user through our own
  tables, so it is a "who ran this" handle inside AWS. Leave it out unless per-run
  reconciliation is really needed: per-`callKind` totals already cover workflows.

Each value is a fixed id, so the helper should check it against the AWS pattern and
drop a key that doesn't fit, never the call.

### Bedrock's limits (Converse and ConverseStream API reference)

| | Limit |
|---|---|
| Entries | at most **16** |
| Key | 1–256 characters, `[a-zA-Z0-9\s:_@$#=/+,-.]{1,256}` |
| Value | 0–256 characters, `[a-zA-Z0-9\s:_@$#=/+,-.]{0,256}` |
| Over a limit | the request fails with a validation error |

`,-.` in that class is a range, which allows `,`, `-` and `.`. Our `callKind` values
(snake_case), stack prefixes, UUIDs and `run-` ids all fit. Four keys is far under 16.
**A validation error fails the model call**, so a value that doesn't fit has to be
dropped before the request is sent.

## 4. Prompt cache and token cost

- **Outside the cached prefix.** `requestMetadata` is a top-level request field like
  `serviceTier`. It is not inside `system`, `toolConfig` or `messages`, the three parts
  Bedrock prefix-matches. It isn't sent to the model as tokens, so it adds no input
  tokens and has no prompt cost.
- **Invisible to our cache hashes.** `compute_prefix_fingerprint`
  (`agents/main_agent/session/hooks/prefix_fingerprint.py:71`) hashes only tool specs,
  the system prompt and messages. So does the stateless `messagesHash` key in
  `workflow_prompt.py` and api-converse. A value that changes per call (a `run`) rotates
  no `toolConfigHash`, `systemPromptHash` or `historyHash`, and can't make a hit read as
  a miss.
- **Agent cache.** Only a per-Agent key would ever be in the agent build's
  configuration, and an Agent already keys its own entry. A per-call value must never go
  into `ModelConfig` (§2), for correctness reasons as well as cache-key churn.
- **TTFT.** Building a four-entry dict adds no awaited I/O. The turn-path I/O inventory
  test doesn't change.

## 5. What reconciliation would actually look like

Invocation logs carry `requestId`, token counts and `requestMetadata` per call. CUR
carries dollars per model and usage type, not per request. So "bill per `callKind`" is:

1. Sum invocation-log tokens by `requestMetadata.callKind` and model, and price them,
   or join log `requestId`s to CUR line items as AWS suggests.
2. Compare with `C#` rows grouped by `callKind` and model.

Our `C#` rows don't store the Bedrock `requestId`, so a per-call join would need that
added on every writer too. Grouped totals don't need it.

## 6. The cost and risk: invocation logging

The tags are worth nothing without logging, and logging is the decision that needs a
flag. Before any tagging PR, answer these:

- **It stores prompts and answers.** Text data delivery writes every request and response
  body (user messages, documents, tool results) to S3 or CloudWatch. That is a new copy of
  user content, under a new retention and access policy, for every user. Whether a
  metadata-only configuration (all data-delivery types off) still records token usage and
  `requestMetadata` is **unverified**. Test that on dev before anything else, because it
  decides whether this is a small change or a data-handling review.
- **It is account- and Region-wide.** One logging configuration per Region covers every
  Bedrock caller in the account, not just this stack. A deployment sharing an account
  would log another team's traffic.
- **It costs money and adds AWS resources** (a bucket or log group, a role, a KMS key),
  which is exactly what CLAUDE.md's flag rule is for: an in-development
  `BEDROCK_INVOCATION_LOGGING_ENABLED`, default off, with tagging on only while it is on.

## 7. If it is built

One PR, after the logging decision:

- `apis/shared/costs/request_metadata.py`: `request_metadata_for(call_kind, *, agent_id=None, run_id=None) -> dict[str, str]`,
  which validates against the AWS pattern, drops what doesn't fit and returns `{}` while
  the flag is off. An empty dict sends nothing: Strands omits the key when it is falsy.
- `to_bedrock_config` and each raw-`converse` site in §2 call it.
- Tests: the key set is closed (no field named like a user or session id can be passed
  through); a request built with and without metadata gives identical
  `compute_prefix_fingerprint` output; a value outside the pattern is dropped, not sent.
- No `toolConfig` change, so no tool-spec digest or `measure_tool_spec_tokens.py` run is
  needed.

## Sources

- strands-agents 1.70.0 wheel, `strands/models/bedrock.py`, lines 501, 544, 820, ~1955.
- Bedrock API reference, Converse and ConverseStream, `requestMetadata`.
- Bedrock user guide, "Per-request metadata tagging" (`cost-mgmt-request-metadata.html`).
- AWS What's New, Cost Categories for Amazon Bedrock (2026-12-15), as cited in
  [`../research/2026-12-18.md`](../research/2026-12-18.md).
