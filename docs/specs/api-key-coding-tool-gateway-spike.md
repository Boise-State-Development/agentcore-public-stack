# Coding-tool gateway: PR-0 spike findings

> **Status (2026-12-04):** a historical record of the PR-0 spike, kept as
> written. The gateway it fed is built and merged (#2591 to #2681), and the
> spec ([`api-key-coding-tool-gateway.md`](api-key-coding-tool-gateway.md)
> §5.4 to §5.11, §10) describes the code as built. This spike covered Claude on
> `/anthropic` only; the open-weight and GPT pass-through and `/v1/responses`
> came later (spec §5.7, §5.11). Where the two differ, the spec wins.

**Date:** 2026-11-30
**Spec:** [`api-key-coding-tool-gateway.md`](api-key-coding-tool-gateway.md) (§6, PR-0)
**Where:** the dev deployment, us-west-2. Wire questions were asked with a
developer's SSO role; every IAM answer was asked again from **inside the dev
app-api task** under its task role, through ECS Exec.
**Fixture:** `backend/tests/fixtures/bedrock_anthropic_messages_tool_stream.sse`,
replayed by `backend/tests/apis/test_bedrock_anthropic_stream_fixture.py`.

Every answer below was proven live unless it says otherwise.

## Answers

| # | Question | Answer | Evidence |
| --- | --- | --- | --- |
| F1 | Which header form does `/anthropic/v1/messages` accept? | **Both.** The minted token works in `x-api-key` and in `Authorization: Bearer`. With neither: 403. `anthropic-version` is optional: a request without it got 200. | `x-api-key` → 200; `Authorization: Bearer` → 200; no auth → 403 `{"type":"error","error":{"type":"permission_error","message":"Authorization header is missing"}}` |
| F2 | Which IAM action does the route evaluate? Does the task role hold it? | **`bedrock:InvokeModel`**, for JSON and for `stream: true` alike (not `InvokeModelWithResponseStream`). The task role already holds it (sid `BedrockInvokeModel`) plus `bedrock:CallWithBearerToken` (sid `BedrockRuntimeCallWithBearerToken`). **No IAM change.** | In-task, caller `…AppApiAppApiTaskDefinitio…` (task role): Sonnet 4.6 and Haiku 4.5, JSON and stream, all 200. The action name comes from the deny text on a refused call: "is not authorized to perform: bedrock:InvokeModel on resource: arn:aws:bedrock:::foundation-model/anthropic.claude-sonnet-4-6", on a `stream: true` request. |
| F3 | Does the stream carry `ping`? | **Rarely.** No ping in a 1.3 s tool-use turn. One ping in a 51 s extended-thinking turn (913 events, largest gap between chunks 2.35 s). Keep our own 15 s ping (§5.4 step 5): it costs nothing, and Bedrock's single ping is no promise. | `stream_capture` and the thinking probe below. |
| F4 | Usage on a cache-hit turn; does usage carry `cache_creation.ephemeral_1h_input_tokens`? (review #6) | **Yes, exactly.** Every response carries `cache_creation: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}` next to the flat `cache_creation_input_tokens`. A `ttl: "1h"` breakpoint reports its whole write in the 1h field. A second call reads it back as `cache_read_input_tokens`. `input_tokens` excludes the cache buckets. In a stream the split is on `message_start` only; `message_delta.usage` has the flat totals. | 5m write: `{"input_tokens":9,"cache_creation_input_tokens":11712,"cache_read_input_tokens":0,"cache_creation":{"ephemeral_5m_input_tokens":11712,"ephemeral_1h_input_tokens":0},…}`. 1h write: same with `"ephemeral_5m_input_tokens":0,"ephemeral_1h_input_tokens":11712`. Each read: `"cache_creation_input_tokens":0,"cache_read_input_tokens":11712`. |
| F5 | Exact error bodies for a rejected `anthropic-beta` value and for `context_management` | Anthropic-shaped bodies with Anthropic's own wording, so Claude Code's retry matching works on a byte-for-byte pass-through. A real beta value and `context_management` **with** its beta are accepted. | Bogus beta → 400 `{"type":"error","error":{"type":"invalid_request_error","message":"Unexpected value(s) \`bogus-feature-2099-01-01\` for the \`anthropic-beta\` header. Please consult our documentation at platform.claude.com/docs or try again without the header."}}`. `context_management` without beta → 400 `"context_management: Extra inputs are not permitted"`. With `anthropic-beta: context-management-2025-06-27` → 200. `interleaved-thinking-2025-05-14` → 200. Unknown top-level field → 400 `"not_a_field: Extra inputs are not permitted"`. Missing `max_tokens` → 400 `"max_tokens: Field required"`. |
| F6 | Which model-id forms does it accept? | **Only `us.` profile ids.** `global.` ids are refused by an organization service control policy, for SSO users and the task role alike. Bare `anthropic.…` ids need provisioned throughput. Anthropic ids (`claude-sonnet-4-6`) are unknown, so §5.4's alias rewrite is required. The dev catalog's 7 Claude models are all `us.` ids, so nothing in the catalog is affected. The `model` Bedrock echoes back is inconsistent between models. | `us.anthropic.claude-sonnet-4-6`, `us.anthropic.claude-haiku-4-5-20251001-v1:0` → 200. `global.…` → 403 "…with an explicit deny in a service control policy…" (also in-task). `anthropic.claude-haiku-4-5-20251001-v1:0` → 400 "Invocation of model ID … with on-demand throughput isn't supported. Retry your request with the ID or ARN of an inference profile that contains this model." `claude-sonnet-4-6`, `claude-haiku-4-5`, `claude-haiku-4-5-20251001` → 400 "The provided model identifier is invalid." Echoed `model`: `claude-sonnet-4-6` for Sonnet 4.6, `anthropic.claude-haiku-4-5-20251001-v1:0` for Haiku 4.5. Catalog: read-only scan of the dev managed-models table, 19 models, 0 `global.` ids. |
| F7 | Which count-tokens path works for our ids? (§5.5) | **SigV4 `CountTokens` on the base model id.** `bedrock-runtime` `/anthropic/v1/messages/count_tokens` returns **200** with a Coral `UnknownOperationException` body, so a naive forward looks like success; never use it. Mantle `count_tokens` works only for Mantle-roster models: in us-west-2 that is `anthropic.claude-haiku-4-5` alone. boto3 `count_tokens(modelId="anthropic.claude-sonnet-4-6")` works from SSO and in-task (already granted: `bedrock:CountTokens`). The profile id is refused. | runtime route → 200 `{"Output":{"__type":"com.amazon.coral.service#UnknownOperationException"},"Version":"1.0"}`. Mantle with `us.anthropic.claude-sonnet-4-6` or `anthropic.claude-sonnet-4-6` → 404 `not_found_error` "The model '…' does not exist"; with `anthropic.claude-haiku-4-5` → 200 `{"input_tokens":10}`. `CountTokens` base id → 27 tokens (in-task: 27); profile id → `ValidationException` "The provided model doesn't support counting tokens." Messages `input_tokens` for the same prompt was 10, so `CountTokens` reads about 17 high (it counts the InvokeModel body). |
| F8 | Does a 5 MB body survive CloudFront? (review #22) | **Yes.** A 5,242,986-byte JSON POST to dev `/api/chat/api-converse` with a bad key got app-api's own 401 in 1.25 s. Bedrock `/anthropic` also reads a 5 MB body and refuses it only on token count. | Edge → app-api: `401`, `server: uvicorn`, `via: 1.1 ….cloudfront.net (CloudFront)`, body `{"detail":"Invalid or expired API key"}` (a 60-byte control got the same). Bedrock direct, 5,242,980 bytes → 400 `"prompt is too long: 2960729 tokens > 1000000 maximum"`. |
| F9 | Capture one real tool-using stream | **Done.** Sonnet 4.6, two tools offered, one text block then two `tool_use` blocks, `stop_reason: tool_use`. Only `msg_bdrk_…` and `toolu_bdrk_…` ids were replaced (`…SCRUBBED01`, `…SCRUBBED02`); the stream had no account id, ARN or request id in its body. Request ids travel only in the `x-amzn-requestid` response header, which is not in the fixture. | `content-type: text/event-stream`; events `message_start`, `content_block_start/delta/stop` ×3, `message_delta`, `message_stop`; first byte 0.77 s. `diff` against the raw capture changes exactly 3 lines. |

## Other wire facts for PR-2

- Response headers from `/anthropic` are only `connection`, `content-length`
  or `transfer-encoding`, `content-type`, `date` and `x-amzn-requestid`.
  There is no `retry-after` and no `anthropic-*` header to forward. A 429
  needs our own integer `retry-after` (§5.4 step 6).
- Ids carry a `_bdrk_` infix (`msg_bdrk_…`, `toolu_bdrk_…`). Clients treat ids
  as opaque, so nothing to rewrite.
- `message_delta.usage` repeats `input_tokens` and the cache totals, and its
  `output_tokens` is the final count. `message_start.usage.output_tokens` is a
  small non-zero placeholder (3 in the fixture, 26 in another capture), not
  zero. Cost must read the last `message_delta`, never `message_start`.
- Thinking streams work on the route (`thinking: {type: enabled}`), so §5.4
  serves thinking to Anthropic clients with no extra handling.

## Unproven or not tested

- **Throttle body.** No 429 was provoked, so the exact throttling body and
  status are unrecorded. PR-2 should map one when it first appears in dev
  logs.
- **5 MB through app-api to Bedrock in one hop.** Each leg was proven alone
  (edge → app-api, and a direct call to Bedrock). The joined path arrives with
  PR-2.
- **IAM is proven for the current task role only.** A role change in CDK
  would need the same in-task check again. PR-2's first dev deploy still makes
  one live `/v1/messages` call as its acceptance (plan review #3).

## How it was run

Wire probes ran from a laptop with the dev SSO role and the repo's own
`apis.shared.bedrock.bearer_token.generate_bedrock_bearer_token`, calling
`https://bedrock-runtime.us-west-2.amazonaws.com/anthropic/v1/messages` with
`httpx`. Scripts printed status codes, header names and response bodies only,
and asserted the minted token never appeared in a body.

The IAM probe ran the same code inside the dev app-api container:

```bash
export AWS_PROFILE=<dev profile>
export AWS_REGION=us-west-2
export B64="$(gzip -9c < intask.py | base64 | tr -d '\n')"
sleep 90 | aws ecs execute-command --cluster <prefix>-ecs-cluster \
  --task <task id> --container app-api --interactive \
  --command "sh -c 'cd /app/src && echo $B64 | base64 -d | gunzip | /app/.venv/bin/python -u - 2>&1 | cat'"
```

Gotcha: without the `sleep … |` holding local stdin open, a non-TTY caller's
stdin hits EOF at once and the Session Manager plugin closes the session after
the first second. A short command looks fine; anything that waits on the
network prints its first line and then nothing, with no error.
