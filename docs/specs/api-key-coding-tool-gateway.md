# Coding-tool gateway: OpenAI- and Anthropic-compatible routes for API keys

**Status:** Built. Every PR in §6 is merged into `develop` (2026-11-30 to
2026-12-03), and the gateway is on in the `development` GitHub environment
(`CDK_API_KEY_GATEWAY_ENABLED=true`, `features.apiKeyGateway: true` in
`environment.development.ts`). It is **off in production**; what is left
before turning it on there is in §10. Sections 5.4 to 5.11 describe the code
as built.
**Date:** 2026-11-19 (design); status updated 2026-12-04
**Targets branch:** `develop`
**Related:** `backend/src/apis/app_api/chat/converse_routes.py` (the original
API-key route), `backend/src/apis/app_api/v1/` (the gateway),
[PR-0 spike findings](api-key-coding-tool-gateway-spike.md),
`docs/specs/quota-requests-and-extensions.md` (who pays),
`docs/specs/model-retirement.md` (`resolve_effective_model`), the model-access
rule in `CLAUDE.MD` (`grants_model_access`).

---

## 1. Summary

Add five routes to app-api that speak the wire formats coding tools
already use, authenticated by the API keys users mint today:

| Route | Format | Used by |
| --- | --- | --- |
| `POST /v1/messages` | Anthropic Messages | Claude Code, the `anthropic` SDKs, Cline, Zed, opencode, Aider |
| `POST /v1/messages/count_tokens` | Anthropic Messages | Claude Code (`/context`); optional |
| `GET /v1/models` | both | model pickers in every client above |
| `POST /v1/chat/completions` | OpenAI Chat Completions | the `openai` SDKs, Jupyter/RStudio notebooks, Continue, Cline, Cursor (custom key), most other tools |
| `POST /v1/responses` | OpenAI Responses (GPT and Kimi K3 only, added in PR-8) | Codex CLI, the `openai` SDKs' `responses` API |

A user points a tool at `https://<host>/api` (Anthropic clients) or
`https://<host>/api/v1` (OpenAI clients) with their platform API key. Every
call runs through the checks `api_converse` already makes (key, rate limit,
real user, quota, retired models, RBAC, routing) and is priced into the same
cost rows, so quotas, chargeback and the admin cost dashboards cover it with no
new reporting.

The key research finding (§4) makes this smaller than it looks: **Bedrock
itself already serves the Anthropic Messages API for Claude**, on
`bedrock-runtime`'s `/anthropic` route. So `/v1/messages` is an authenticated
pass-through, not a translator. Only `/v1/chat/completions` on a Claude model
needs translation.

**Which upstream serves which model.** The catalog row picks the route's
behaviour and the Bedrock host, after the shared guard (§5.3) has run:

| Catalog row | `/v1/messages`, `count_tokens` | `/v1/chat/completions` | `/v1/responses` | Bedrock host |
| --- | --- | --- | --- | --- |
| Claude, `provider: bedrock` | pass-through (§5.4) | translated to Anthropic Messages (§5.7) | 400, names `/v1/messages` | bedrock-runtime `/anthropic/v1/messages` (counts: SigV4 `CountTokens`, §5.5) |
| `provider: mantle` (Kimi K2.5, GLM-4.7, Qwen3 Coder Next, GPT on Mantle) | 400 (counts: 404) | pass-through | GPT and Kimi K3 only | `bedrock-mantle.<region>.api.aws`, base `/v1`, or `/openai/v1` for GPT, Gemma 4 and Grok |
| `provider: bedrock-responses` (Kimi K3, GPT on bedrock-runtime) | 400 (counts: 404) | pass-through | GPT and Kimi K3 only | bedrock-runtime `/openai/v1` |
| GPT-6.1 Sol, GPT-6.2 Sol | 400 | 400, names `/v1/responses` (`NOT_SERVED_ON_CHAT_COMPLETIONS`) | pass-through | as their provider |
| Any other Bedrock row (Nova, Llama, a Converse GLM-5 row) | 400 `model_not_served` | 400 `model_not_served` | 400 | none; `/v1/models` omits them |

The predicates are `upstream_openai.serves_chat_completions` and
`serves_responses`.

## 2. Why

CS courses, research labs working in Jupyter or RStudio, and staff developers
each buy personal coding-assistant subscriptions ($20 to $200 a month) or
personal API accounts. That spend sits outside the university's AWS account,
outside our quotas, and outside the chargeback grants that quota extensions
already track. The platform already has the pieces those users need: Bedrock
access, per-user model grants, quotas, cost tracking and API keys. What it
lacks is an endpoint their tools can talk to.

Prior art: UC Irvine's [ZotGPT Gateway](https://www.zotgpt.uci.edu/services/gateway/clients)
publishes setup guides for pointing Claude Code, VS Code and opencode at a
campus gateway. Theirs is built on Portkey. Ours stays inside this repository
and this AWS account.

## 3. What exists today, and the gaps

`POST /chat/api-converse` runs this pipeline. Since PR-1, every step except
the last lives in `authorize_api_key_call()` (`apis/app_api/chat/api_key_guard.py`),
which every API-key route calls:

| Step | What it does | Where |
| --- | --- | --- |
| 1 | Validate `X-API-Key` (SHA-256 lookup, expiry) | `_validate_api_key` |
| 1.5 | 60 requests/minute per key, fail-open | `_check_rate_limit` |
| 2.5 | Read the owner's real roles from the Users table, fail closed on no profile | `_build_user_from_api_key` |
| 2.6 | Quota check: 403 on "no tier" (PR-1, D1), fail-open on error | guard step 4 |
| 2.65 | Retired model → successor, or 410 | `resolve_effective_model` |
| 2.7 | RBAC model access via the one shared predicate | `can_access_model` → `grants_model_access` |
| 2.8 | Provider routing: Bedrock Converse vs Mantle vs bedrock-runtime Responses | `_resolve_model_routing` |
| 2.9 | In-flight cap (16 boto3 worker slots per task) for Converse paths | guard step 8, `bedrock_offload.py` |
| after | Price the call and write a `C#` cost row under the `api-converse-<key>` pseudo-session | `record_api_key_call_cost` (`chat/api_key_costs.py`, PR-2) |

All of that carries over. What a coding tool needs and the route lacks:

1. **Tool calling.** `ConverseMessage.content` is a `str` and no `toolConfig`
   is ever sent. A coding agent is nothing but tool calls ("read this file",
   "run this command"), so today's endpoint cannot serve one at all.
2. **The wire formats.** Our SSE event names are our own. Anthropic clients
   expect Anthropic's events; OpenAI clients expect `chat.completion.chunk`
   frames ending in `data: [DONE]`.
3. **Client-placed prompt caching.** Claude Code marks cache breakpoints with
   `cache_control`. A gateway that drops them bills every turn as uncached
   input, with no error.
4. **Images and multi-part content.**
5. **`Authorization: Bearer`.** OpenAI clients send the key that way.
   Anthropic clients send `x-api-key` (which we already read, since headers are
   case-insensitive) or `Authorization: Bearer` (`ANTHROPIC_AUTH_TOKEN`).
6. **`GET /v1/models`.**
7. **Limits sized for agents.** See §5.8.

## 4. Research: Bedrock already speaks both formats

From the Bedrock user guide,
[Inference using Anthropic Messages API](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-messages-api.html)
and [Chat Completions API](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html):

- **`bedrock-runtime` serves the Anthropic Messages API for Claude** at
  `https://bedrock-runtime.{region}.amazonaws.com/anthropic/v1/messages`, in
  every Region that has Claude. The documented auth is a Bedrock API key or a
  short-term Bedrock bearer token in `x-api-key`, with an `anthropic-version`
  header. The body is the Anthropic body, `model` included, with Bedrock model
  ids (`us.anthropic.claude-sonnet-5`). Tools, vision, prompt caching,
  extended and adaptive thinking, structured outputs and mid-conversation
  system messages are all listed as supported.
- **`bedrock-runtime` serves OpenAI Chat Completions** at `/openai/v1` for the
  OpenAI and open-weight families (the docs' example is `openai.gpt-oss-120b`).
  Claude is not on that surface. Bedrock Mantle serves the same API for its
  roster.
- **Token counting:** the docs point cross-Region-only Claude models at the
  `bedrock-mantle` `count_tokens` path
  ([Count tokens](https://docs.aws.amazon.com/bedrock/latest/userguide/count-tokens.html)),
  but the spike found it works only for Mantle-roster models; §5.5 uses the
  SigV4 `CountTokens` operation instead (F7).

What we already have that this reuses:

- `apis/shared/bedrock/bearer_token.py` mints the short-term token from the
  task role's credentials. app-api already uses it for Mantle and the
  bedrock-runtime Responses surface.
- The app-api task role already holds `bedrock:CallWithBearerToken`
  (`app-api-iam-grants.ts:695`, sid `BedrockRuntimeCallWithBearerToken`).

Claude Code's own
[gateway compatibility guide](https://code.claude.com/docs/en/llm-gateway-protocol.md)
says what a gateway must do. The rules that shape this design:

- Forward `anthropic-version` and `anthropic-beta` **verbatim**; do not
  allow-list beta values, since the set changes every release. (Live check
  r6 found one value Bedrock refuses that Claude Code 2.1.112 does not
  recover from; §5.4 step 4 drops it.)
- Forward the `system` array and `cache_control` markers unchanged; never
  flatten block content to strings.
- **Forward upstream error bodies unmodified.** Claude Code's automatic
  recovery (dropping a rejected beta, `context_management`, `output_config`,
  mid-conversation system messages) matches on the upstream's wording. An
  Anthropic-format client pointed at a Bedrock upstream sends features Bedrock
  rejects, and this retry path is how those turns still succeed.
- Stream event by event; never buffer. End with `message_delta` and
  `message_stop`.
- Keep bytes flowing. Claude Code aborts a stream after its idle watchdog, and
  during a long thinking pause the upstream's `ping` events may be the only
  bytes. The guide notes Bedrock's event stream has no pings. The `/anthropic`
  route does send them, but rarely: one `ping` in a 51-second thinking turn,
  none in short turns (spike finding F3). We still send our own.
- `retry-after` in integer seconds; above 60 makes Claude Code stop retrying.
- Model discovery is `GET /v1/models?limit=1000` with a 3-second timeout and
  no redirects. It keeps entries whose `id` contains `claude` or `anthropic`,
  and runs only when `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1`.

## 5. Design

### 5.1 Base URL and paths

CloudFront's `/api/*` behavior strips `/api` and forwards to the app-api ALB
(`spa-distribution-construct.ts`, the `api-path-strip` function). New routers
mount at the app-api root under `/v1`, which no existing route uses:

| Client | Configured base URL | Request path at the edge | Path at app-api |
| --- | --- | --- | --- |
| Anthropic (`ANTHROPIC_BASE_URL`) | `https://<host>/api` | `/api/v1/messages` | `/v1/messages` |
| OpenAI (`base_url`) | `https://<host>/api/v1` | `/api/v1/chat/completions` | `/v1/chat/completions` |

The `/api/*` behavior already forwards `Authorization` and every other viewer
header (`ALL_VIEWER_EXCEPT_HOST_HEADER`, caching disabled). The TUI's
`Authorization: BFF` traffic, verified live against a deployed dev
environment, proves this path. Claude Code's
`HEAD /api/hello` warm-up probe becomes `/api/api/hello` and 404s, which the
guide says is harmless.

### 5.2 Credentials

- Accept the platform key in `x-api-key` **or** `Authorization: Bearer <key>`.
  If both are present and differ, refuse with 401. `X-API-Key` on
  `/chat/api-converse` is unchanged.
- On app-api, a `Bearer` value is only ever a platform API key checked by
  `ApiKeyService.validate_key`. It is never decoded as a JWT. This keeps the
  `CLAUDE.MD` rule that `get_current_user_trusted` stays off app-api.
- No middleware change. `SessionRefreshMiddleware` resolves only the `BFF`
  scheme and lets `Bearer` fall through
  (`apis/shared/middleware/session_refresh.py:91-99`), and
  `CSRFMiddleware` enforces only when a session cookie is present.
- **The client's credential never goes upstream, and ours never comes back.**
  The upstream request carries a freshly minted bearer token (re-minted per
  request, as `bedrock_responses.py` does, because a frozen token works only
  until it expires). That token is never logged, never echoed in an error, and
  never returned. Tests assert both directions (§7).

### 5.3 One shared guard: `authorize_api_key_call()`

Extract steps 1 through 2.9 of `api_converse` into one function in a new
`apis/app_api/chat/api_key_guard.py`:

```python
@dataclass
class ApiKeyCall:
    key: ValidatedApiKey
    user: User                     # hydrated, never synthesized
    model_id: str                  # after retirement redirect
    record: Optional[ManagedModel]
    provider: str                  # "bedrock" | "mantle" | "bedrock-responses"
    api_mode: MantleApiMode
    region: Optional[str]
    release_slot: Callable[[], None]

async def authorize_api_key_call(raw_key: str, model_id: str, *,
                                 transport: Literal["converse", "async"],
                                 rate_limit: RateLimitPolicy = ...) -> ApiKeyCall: ...

async def authenticate_api_key(raw_key: str, *,
                               rate_limit: RateLimitPolicy = ...) -> tuple[ValidatedApiKey, User]: ...
```

The guard decides whether a call takes an in-flight slot from the provider
it resolves plus `transport`: `"converse"` (boto3 on the worker pool) takes
one for Bedrock-provider models, `"async"` never does. `authenticate_api_key`
is steps 1 to 3 alone, for a route that runs no model (`GET /v1/models`).

Quota is always enforced, on every API-key route, api-converse included
(D1). A user with no quota tier gets 403 "no quota assigned". There is no
`require_quota_tier` switch, because it would always be on. Detect "no tier"
as `tier is None` on the checker result, not `quota_limit is None` (an
unlimited *allowed* result also has no limit).

It raises one typed `ApiKeyCallRefused(status, kind, message, retry_after)`.
Each route renders that refusal in its own format:

| Format | Error body |
| --- | --- |
| api-converse | `{"detail": "..."}` (unchanged) |
| Anthropic | `{"type": "error", "error": {"type": "rate_limit_error", "message": "..."}}` |
| OpenAI | `{"error": {"message": "...", "type": "rate_limit_exceeded", "code": "..."}}` |

Status codes stay as today (401, 403, 410, 429). `api_converse` is
rewritten to call the guard first, as its own PR, in two commits. Commit 1 is
a pure extraction, apart from one ordering change: the empty-`messages` 400
now comes before the key check, so a malformed body spends no rate-limit token
or quota read. Commit 2 closes the no-tier hole on api-converse (fail-open
becomes 403). The
2026-11-19 audit found no key holder without a tier in dev or prod, so commit
2 refuses nobody today. The existing tests are the safety net for commit 1: `test_api_converse_mantle.py`,
`test_api_converse_offload.py`, `test_api_converse_prompt_cache.py`,
`test_api_converse_cache_classification.py`, `test_converse_cost_accounting.py`,
`test_model_access_convergence.py` and `test_pbt_model_access.py` under
`backend/tests/routes/`.

This is also why the guard comes first: there must be exactly one place that
decides whether an API-key call may run. The model-access check has already
diverged twice in this repo when it existed in more than one place.

### 5.4 `POST /v1/messages`: authenticated pass-through

1. Parse the JSON body. Read `model` and `stream`; leave everything else alone.
2. Resolve `model` to a catalog row. Accept the catalog id
   (`us.anthropic.claude-sonnet-4-6`) and the Anthropic id Claude Code sends
   by default (`claude-sonnet-4-6`). The Anthropic id resolves through a
   small alias index built from the enabled catalog rows: strip the profile
   prefix and `anthropic.`, then also the `-vN:M` suffix, then also the date,
   so `us.anthropic.claude-haiku-4-5-20251001-v1:0` answers to
   `claude-haiku-4-5-20251001` and `claude-haiku-4-5`, the ids Claude Code
   sends. When two rows answer to one alias the call is refused with a 400
   naming both ids; one is never picked silently. Rewrite `model` to the
   catalog id. That and `metadata.user_id` (below) are the only changes to
   the body. The rewrite is required: Bedrock answers 400 "The
   provided model identifier is invalid." to `claude-sonnet-4-6`, and 400
   "on-demand throughput isn't supported" to a bare `anthropic.` id (F6). Do
   not trust the `model` Bedrock echoes back either; it is `claude-sonnet-4-6`
   for Sonnet 4.6 but `anthropic.claude-haiku-4-5-20251001-v1:0` for Haiku 4.5.
   Price from the catalog id the guard resolved.

   **`metadata.user_id`.** Bedrock accepts only `[A-Za-z0-9_-]{1,256}` there
   and answers anything else with 400 "Request metadata contains a value that
   violates the regular expression". Claude Code 2.1.112 sends a JSON string
   (`{"device_id": ..., "account_uuid": "", "session_id": ...}`), so every
   call failed (live check r6, bug 1). A value outside that pattern is
   replaced by its SHA-256 hex (`safe_metadata` in `messages.py`): one
   session's calls still share a value, and the device id never goes
   upstream. A value Bedrock accepts is left alone. count_tokens and
   `/v1/chat/completions` already drop `metadata`.
3. Run the guard. A model whose provider is not Bedrock Claude gets a 400 in
   Anthropic's error format. v1 serves Claude only on this route.
4. Send the request to `bedrock-runtime.{region}/anthropic/v1/messages` with
   async `httpx`, using the minted token, the client's `anthropic-version` and
   `anthropic-beta` headers, and nothing else from the client. `anthropic-beta`
   goes through as sent except for the values in `BEDROCK_REFUSED_BETAS`
   (`upstream_anthropic.py`), which are dropped; a header left empty is not
   sent. The list is a deny-list on purpose: today it holds only
   `prompt-caching-scope-2026-01-05`, which Bedrock answers 400 to and Claude
   Code 2.1.112 sends and does not retry without (live check r6, bug 2). Add a
   value only once Bedrock has been seen refusing it. The SPA snippet also
   sets `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` (§5.10), so a value Bedrock
   starts refusing later does not break Claude Code before the list catches up.
5. **Streaming:** relay each SSE frame the moment it arrives. While relaying,
   read `message_start.message.usage` and each `message_delta.usage` to build
   the cost. If no frame has arrived for 15 seconds, send our own
   `event: ping`. That covers Claude Code's watchdog, CloudFront's 60-second
   origin read timeout (`spa-distribution-construct.ts:227`) and the ALB's
   60-second idle timeout. Pings are harmless if Bedrock sends its own too.
6. **Errors:** forward Bedrock's status and body byte for byte (§4) for the
   errors the client can act on (400, 404, 413, 429, 529), adding an integer
   `retry-after` (5) to 429, 503 and 529. An upstream 401 or 403 is our fault
   (IAM, an SCP, a bad minted token), not the user's key, and its body names
   our account and role: it becomes a 502 `api_error` with fixed text, and the
   real body goes to the log. No body containing `arn:aws:` is ever relayed.
   Every refusal logs `type=<Bedrock's error type> reason=<tag>`
   (`UpstreamError.log_reason`), where the tag comes from a fixed table of
   Bedrock wordings (`beta_header`, `metadata`, `prompt_too_long`,
   `unknown_field`, else `other`). The message text is never logged, since it
   can quote the request. `/v1/chat/completions` logs the same.
7. **Cost:** record when the upstream stream closes, however it closes, so a
   client disconnect still records what Bedrock already billed. A disconnect
   after `message_start` still costs the input and cache tokens, and on a
   coding turn those are most of the bill. A stream that ends with no
   `message_delta` has no real output count (`message_start`'s is a
   placeholder): the row takes the number of streamed content deltas and is
   marked `usageEstimated`, which keeps it out of cache classification. The
   row also carries `apiSurface: "v1-messages"` and prefix fingerprints of the
   body with every `cache_control` key removed (Claude Code moves its marker
   each turn).
   Map the usage like this:

   | Anthropic usage | Our usage dict |
   | --- | --- |
   | `input_tokens` | `inputTokens` |
   | `output_tokens` (last `message_delta`) | `outputTokens` |
   | `cache_read_input_tokens` | `cacheReadInputTokens` |
   | `cache_creation_input_tokens` | `cacheWriteInputTokens` |
   | `cache_creation.ephemeral_1h_input_tokens` (`message_start` only) | the 1h share of the writes, priced at 2× input (D4) |

   Bedrock fills the `cache_creation` split exactly (F4): a `ttl: "1h"`
   breakpoint reports its whole write under `ephemeral_1h_input_tokens`, and a
   default one under `ephemeral_5m_input_tokens`. The split rides on
   `message_start` only; `message_delta.usage` carries the flat totals.

   Anthropic's `input_tokens` excludes the cache buckets, the same as Converse,
   so no inclusive-to-exclusive correction is needed (the OpenAI surfaces need
   one; see `usage_normalization.py`). Rows use the existing
   `api-converse-<key>` pseudo-session, so the release ledger
   (`ledger_rollups.py:178`), per-user cost summaries and quota already count
   them with no change.
8. **No worker slot.** The call is async `httpx` and holds no boto3 thread, so
   the in-flight cap does not apply. That matches how the Mantle surfaces are
   treated today. §5.8 adds a per-key concurrency cap instead.
9. **We add nothing to the prompt:** no cache points (the client places them),
   no system text, no guardrail. We do not log content, only ids and counts.

### 5.5 `POST /v1/messages/count_tokens`

count_tokens obeys D1: a user with no quota tier gets 403. It checks the tier
only, never spend, and writes no cost row. A Claude model that CountTokens does
not support is counted with `anthropic.claude-sonnet-4-6` (a proxy tokenizer,
so newer models may count up to ~1.35x low) instead of a 404, because Claude
Code 2.1.x answers a failed count with a billed Haiku call. Only non-Claude
models get 404. Counts run on their own pool (8 threads, 4 per key, waiting up
to 10 s) and their own rate bucket `v1-count` (600/min).

**Auth-path cache (review r4 #6).** One `/context` sends dozens of counts in a
second or two. Each used to run the key lookup, the key's `lastUsedAt` write
and the owner read on the default thread pool every other route shares; in
dev a 60- or 120-count burst slowed the next api-converse call by 1.1-1.6 s
(live check r6, step 4). count_tokens now keeps the validated key and its
hydrated owner for `AUTH_CACHE_SECONDS` = **5 s**, keyed by the SHA-256 of the
raw key (never the key itself, at most 1024 entries). Counts that arrive
together with nothing cached share one lookup. A refusal is never cached. A
hit skips the `lastUsedAt` write. The `v1-count` rate limit is still spent on
every call, and the tier and model checks still run on every call. The cost
of the cache: a revoked or expired key, or a deleted user, can still count
for up to 5 s. Counts are free and run no model, and every other route checks
the key on each call.

The spike (finding F7) ruled out both forwarding paths this section
first assumed. `bedrock-runtime`'s `/anthropic/v1/messages/count_tokens`
answers **200** with an `UnknownOperationException` body, so a naive forward
would look like success. Mantle's `count_tokens` works only for models on the
Mantle roster, which in us-west-2 has one Claude model. What works is the SigV4
`bedrock-runtime` `CountTokens` operation (boto3 `count_tokens`) on the
**base** model id (`anthropic.claude-sonnet-4-6`, profile prefix stripped).
It is already granted (`bedrock:CountTokens` in sid `BedrockInvokeModel`) and
proven under the task role. It counts the InvokeModel body, so it reads about
17 tokens above Messages `input_tokens` on a short prompt; that is fine for an
estimate.

### 5.6 `GET /v1/models`

One route serves both formats. It lists the catalog models the caller's roles
allow, via `filter_accessible_models` (which delegates to
`grants_model_access`), and drops non-chat models. It also drops every model
no `/v1` route serves. Served means Bedrock Claude (both routes) or an
enabled `provider: mantle` / `bedrock-responses` row that
`/v1/chat/completions` passes through (§5.7, minus the rows in
`upstream_openai.NOT_SERVED_ON_CHAT_COMPLETIONS`) or `/v1/responses` passes
through (§5.11: GPT and Kimi K3, GPT-6.1/6.2 Sol included). A Bedrock Nova or
Llama row is still refused as `model_not_served`. The list is one list for
every format, so a client can be shown a model its route refuses: Claude Code
shows the open and GPT models, and `/v1/messages` refuses them with a message
naming the route that serves each. Each entry carries both
formats' fields, since clients of both read `data[].id` and ignore the rest:

```json
{
  "object": "list",
  "data": [
    {
      "id": "us.anthropic.claude-sonnet-4-6",
      "object": "model", "type": "model",
      "display_name": "Claude Sonnet 4.6",
      "created": 1767225600, "created_at": "2026-01-01T00:00:00Z",
      "owned_by": "bedrock"
    }
  ],
  "has_more": false
}
```

It must answer in under 3 seconds and must never redirect. Cache it per user
for 60 seconds. Catalog Claude ids contain `anthropic`, so they pass Claude
Code's discovery filter.

### 5.7 `POST /v1/chat/completions`

Two branches, picked from the catalog row after the shared guard has run, so
key, rate limit, quota, retirement, RBAC and the open-call cap apply to both.

**Claude (PR-4).** A Claude model is translated from OpenAI to Anthropic
Messages and sent over the §5.4 transport (`v1/openai_translate.py`,
`v1/chat_completions.py`). We chose this over Converse because §5.4 already
does async streaming with no worker slot, and it has one usage parser and one
error path. Translating to Converse would put every IDE stream on the 16-slot
boto3 pool. A Bedrock row that is not Claude (Nova, Llama) gets 400
`model_not_served`, and `/v1/models` does not list it (§5.6).

**Open-weight and GPT models: a pass-through (`v1/upstream_openai.py`).**
Bedrock serves OpenAI Chat Completions for these on two hosts, and the row's
provider picks the host: `provider: mantle` goes to
`bedrock-mantle.<region>.api.aws` on the model's base path (`/v1`, or
`/openai/v1` for GPT, Gemma 4 and Grok, the rule Strands applies), and
`provider: bedrock-responses` goes to bedrock-runtime's `/openai/v1`. The
row's `mantleRegion` pins the region when set. Two real captured tool-call
streams, `backend/tests/fixtures/mantle_kimi_k2_5_tool_stream.sse` and
`bedrock_runtime_kimi_k3_tool_stream.sse`, are replayed by
`tests/routes/v1/test_chat_completions_openai.py`.

The body goes up as the client sent it, with these changes only:

| Change | Why (measured in dev, 2026-12-02) |
| --- | --- |
| `model` is the catalog id | as on every route |
| `stream: true` and `stream_options.include_usage: true`, always | a stream carries no usage without it, so the call could not be priced |
| `temperature` / `top_p` dropped when the row lists them unsupported | Kimi K3 accepts only `top_p: 0.95` |
| GPT: `max_tokens` renamed `max_completion_tokens` | GPT-5.6 and GPT-6 answer 400 "Unsupported parameter: 'max_tokens'" |
| GPT: top-level camelCase keys dropped | GPT-5.6 and GPT-6 answer 400 "Unknown parameter" to any field they do not know, and OpenCode's `@ai-sdk/openai-compatible` provider sends the AI SDK's own `reasoningSummary` to every GPT-5 model (live check r8). Every Chat Completions parameter is snake_case. |
| GPT: a tool call refused with "Function tools with reasoning_effort are not supported" is retried once with `reasoning_effort: "none"`, and later tool calls to that model send `"none"` up front | GPT-5.6 and GPT-6 take function tools on Chat Completions only with reasoning off. The refusal comes before any generation, so the retry bills nothing twice. Reasoning with tools on those models needs `/v1/responses` (§5.11). |

The reply comes back as it is, chunk for chunk, including the models' own
tool-call ids and `reasoning_content` / `reasoning` deltas (D5 is about Claude
thinking and does not apply to a model that streams reasoning itself). The
route adds `: ping` keepalives, drops the forced usage chunk when the client
did not ask for it, and always ends with `data: [DONE]` (Mantle sends none). A
stream that stops before a `finish_reason` ends in an error chunk instead. A
non-streamed request is folded into one `chat.completion` behind `\n`
keepalives, as on the Claude branch. Upstream refusals keep their status and
Bedrock's OpenAI-shaped body; a 401/403 or a body naming an ARN is the fixed
502.

Usage: only the chunk-level `usage` is read (Kimi K3 repeats it inside the
finishing choice). `prompt_tokens` includes `cached_tokens` and
`cache_write_tokens`, so `normalize_usage(OPENAI)` runs once. **A cache bucket
the row has no price for stays in `inputTokens`**: AWS publishes no cache-read
price for Kimi K2.5, GLM or Qwen, and pricing their automatic cache hits at $0
made a cached call 41% cheaper than it is. A stream the client leaves before
the usage chunk is recorded as estimated (request bytes / 4 in, streamed
deltas out).

GPT on Chat Completions **does cache**: on all nine dev GPT rows a second turn
over a 4.6k-token prefix read it all from cache, and the rows price both
buckets. GPT-6.1 Sol and GPT-6.2 Sol refuse function tools on Chat
Completions whatever the effort, so they are in
`NOT_SERVED_ON_CHAT_COMPLETIONS` and get 400 `model_not_served`, whose
message points at `/v1/responses` (§5.11), where they do call tools. A newly
enabled OpenAI-surface row is served at once; probe its tool round trip first
and add it there if it fails.

The upstream call always carries `anthropic-version: 2023-06-01`. Bedrock's
`/anthropic` route answers 400 "anthropic_version: Field required" to a
translated request without it (measured live in dev, 2026-11-30); Anthropic
clients send the header themselves, OpenAI clients never do. No
`anthropic-beta` is sent.

The Anthropic body is built from an allow-list: only the fields in this table
are read, and everything else is dropped without an error.

| OpenAI request | Anthropic request |
| --- | --- |
| `system` / `developer` messages | The leading ones: `system` text blocks, in order. One after the first other message: user text `[system] …` in place (see the caching note below) |
| `content` string or parts (`text`, `image_url` with a `data:` URI) | content blocks (`text`, `image` base64; JPEG, PNG, GIF, WebP). Empty strings are skipped, since Anthropic refuses empty text blocks. Remote image URLs are refused with 400, so the gateway never fetches URLs. Audio and file parts: 400. |
| assistant `tool_calls[]` | `tool_use` blocks (`id`, `name`, `input` = parsed `arguments`; `""` reads as `{}`). The `content: ""` or `null` that usually comes with them adds no block. |
| `role: "tool"` messages | `tool_result` blocks. Consecutive turns of one role merge, so the tool results and a user message right after them form one user turn, results first. |
| `tools[].function` | `tools[]` (`name`, `description`, `input_schema` = `parameters`). A missing or `{}` schema becomes `{"type":"object","properties":{}}`, and a schema with no `type` gets `"object"`. `strict` is not copied: Anthropic's needs a beta header. Non-function tools: 400. |
| `tool_choice` `auto` / `required` / named / `none` | `auto` / `any` / `{"type":"tool","name":…}` / `none` |
| `parallel_tool_calls: false` | `tool_choice.disable_parallel_tool_use: true` (on `auto` when no choice is sent) |
| `max_completion_tokens`, else `max_tokens` | `max_tokens`. Anthropic requires it; when the client sends neither, the catalog row's `maxOutputTokens`, else 8192. That widens the per-request overshoot (§5.8) to the model's whole output cap for clients that omit it. |
| `temperature`, `top_p` | `temperature` clamped to 0..1 (OpenAI's range is 0..2). When both are sent, only `temperature`. Then both follow the catalog row's `supportedParams`, the gate the agent path uses: a row that does not list one drops it. Claude 4.7 and the 5.x models answer 400 "`temperature` is deprecated for this model" to any non-default value, and their rows list neither (measured live on all 7 dev Claude ids). |
| `stop` (string or list) | `stop_sequences` (a list; whitespace-only entries dropped) |
| `stream`, `stream_options.include_usage` | `stream`; the usage chunk below |
| `n > 1`, `logprobs`, `top_logprobs`, `response_format` `json_schema` or `json_object`, `functions` / `function_call`, `audio`, `role: "function"` | 400 in v1. Ignoring them would silently change the answer. Structured output is a follow-up. |
| `user`, `seed`, `frequency_penalty`, `presence_penalty`, `logit_bias`, `store`, `metadata`, `service_tier`, `prediction`, `modalities`, `reasoning_effort`, `verbosity`, `safety_identifier`, `prompt_cache_key`, `prompt_cache_retention`, `web_search_options`, and any unknown field | dropped. `reasoning_effort` is logged by name only, never the body. |

**Prompt caching:** OpenAI clients send no cache markers, so we place them
ourselves, up to Anthropic's four: after the last tool, after the system
prompt, after the last message when there are two or more, and after the
*previous* request's last message (the one before the newest assistant turn).
Anthropic looks for an earlier entry only about 20 blocks back from a
breakpoint, and one coding round trip with parallel tool calls adds a
`tool_use` and a `tool_result` per call. The fourth breakpoint sits where the
previous request wrote, so the next turn reads it however many blocks came
after. Live in dev: after a round trip of 12 parallel tool results, a turn read
7,460 of its 7,463 prompt tokens from the cache. Coding agents re-send 50k to
150k tokens of the same prefix on every tool round trip, so this decides
whether the route is affordable. A cache read costs about a tenth of input.

Late system messages: only the `system` / `developer` messages before the
first other message form the system prompt. One that arrives later (some agent
frameworks add a status note each turn) is folded into user text as
`[system] …` where it stands. Hoisting it would change the system block, and
with it every cache entry from breakpoint 2 on, on each turn that adds one. A
note that lands in a user turn with tool results goes after them, since
Anthropic wants `tool_result` blocks first.

**Response:** a `chat.completion` object, or a `chat.completion.chunk` stream.
Upstream, every call streams (§5.8 "Non-streaming duration"); a non-streamed
request is folded back into one `chat.completion`.
The stream sends `delta.role` first, then `delta.content`, then
`delta.tool_calls`. A tool call's `index` is its own ordinal (0, 1, …), not
Anthropic's content-block index (in "text, tool, tool" the tools are blocks 1
and 2). Its first delta carries `index`, `id`, `type: "function"`,
`function.name` and `arguments: ""`; argument fragments follow as
`input_json_delta` arrives, and a tool that streamed no arguments gets `"{}"`
when its block closes. Then a final chunk with `finish_reason`, a usage chunk
(`choices: []`) when `stream_options.include_usage` is set, and
`data: [DONE]`. After 15 s of upstream silence the stream carries the SSE
comment `: ping`, never an Anthropic `event: ping` frame: the OpenAI SDKs parse
every `data:` as a chunk, and a chunk with no `choices` breaks clients that
read `choices[0]`.

`finish_reason` maps `end_turn`, `stop_sequence` and `pause_turn` to `stop`,
`tool_use` to `tool_calls`, `max_tokens` and `model_context_window_exceeded`
to `length`, and `refusal` to `content_filter`. Usage reports
`prompt_tokens` = input + cache read + cache write, with
`prompt_tokens_details.cached_tokens` = cache read. The cost row is the §5.4
row with `apiSurface: "v1-chat-completions"`, its prefix fingerprints taken
over the translated body.

**Errors.** Refusals use the OpenAI shape
`{"error": {"message", "type", "param": null, "code": <kind>}}` (§5.3).
Bedrock's errors arrive Anthropic-shaped and are converted: status and
`retry-after` unchanged, Bedrock's wording kept in `message`. The §5.4 step 6
rule applies first, so a Bedrock 401/403 or any body naming an ARN is the
fixed-text 502. A 400 whose message starts `prompt is too long` gets
`"code": "context_length_exceeded"` and `"param": "messages"`, wording kept:
OpenAI-format clients (LiteLLM, LangChain) compact or truncate on that code.
A mid-stream error (Bedrock's own `event: error`, or the
stream breaking) becomes `data: {"error": {...}}`, which the OpenAI SDKs
raise, with no `[DONE]` after it. An upstream that ends without
`message_stop` gets the same error frame, never a clean `[DONE]`.

**Thinking stays off on this path in v1 (D5).** With thinking on, Claude
requires earlier thinking blocks to be sent back inside a tool-use loop, and
an OpenAI client has nowhere to keep them. No `thinking` is sent, and any
`thinking`, `redacted_thinking`, `thinking_delta` or `signature_delta` that
arrives anyway is dropped. Anthropic-format clients get thinking through §5.4.

**Cursor.** Its "Override OpenAI Base URL" traffic comes from Cursor's servers,
so the user's key leaves their machine, and its key check may call a default
OpenAI model name we refuse. Test it live before listing Cursor anywhere.

### 5.8 Limits sized for coding traffic

| Limit | Today | Proposal |
| --- | --- | --- |
| Rate limit | 60/min per key on api-converse (`apis/shared/rate_limit.py`) | **Built in PR-2:** `API_KEY_GATEWAY_RATE_LIMIT_PER_MINUTE` (an app-api env var, no CDK plumbing yet) for the `/v1` routes, on its own counter (`RATE#v1#<key>`), so coding traffic never spends a key's api-converse allowance. `Retry-After` is the seconds left in the window, never above 60, on api-converse too. Each tool round trip is one request, Claude Code makes background calls, and subagents run in parallel, so one busy session can pass 60. Start at 120 and measure (D2). |
| Concurrency | none on async paths | **Built in PR-2** (`v1/stream_cap.py`, `MAX_OPEN_CALLS_PER_KEY = 8`): a per-key cap on open `/v1` calls, so one user's subagent fan-out cannot crowd out a task |
| Quota with no tier | 403 on every API-key route since PR-1 (was fail-open on api-converse) | **Decided and done (D1).** No tier means 403 "no quota assigned", in the route's own error format. `/v1` is born closed, and adds `x-should-retry: false` so the SDKs do not retry it. |
| Quota error | fail-open | unchanged |
| Overshoot | quota checked before the call | unchanged: one request at most. The `max_tokens` cap bounds it. |
| Non-streaming duration | CloudFront and ALB cut at 60 s | **Built (review r4 #1).** A 504 there would be worse than slow: the `openai` SDK retries every status ≥ 500 twice, and Bedrock bills each try. So `/v1/messages` and `/v1/chat/completions` always call Bedrock streamed. A status Bedrock refuses with is still returned as that status, since it arrives before any byte. Otherwise the route commits a 200 `application/json` body that sends `\n` every 15 s while the frames are folded, then the JSON (leading whitespace is valid JSON). It carries `Content-Encoding: identity` so the gzip middleware passes it through unbuffered. Shortcut: an error after the first byte can only be a JSON error body under that 200. Still, use `stream=True` for long answers. Coding tools always stream. |
| Request size | 5 MB proven (F8) | Coding agents send multi-MB bodies. A 5 MB JSON body crossed CloudFront → ALB → app-api in dev and got app-api's own 401. Sent straight to Bedrock `/anthropic`, a 5 MB body was read and refused only on token count (400 "prompt is too long"), so the HTTP layer takes it. |
| Keys per user | one; minting revokes the old key (`service.py:38`); 90-day expiry (`service.py:13`) | **Decided (D6): stays at one key per user.** The same key works in every tool. The setup tab (§5.10) says so, and warns that making a new key signs out every tool using the old one. |

### 5.9 Flag, config, infrastructure

- `API_KEY_GATEWAY_ENABLED` / `CDK_API_KEY_GATEWAY_ENABLED`, app-api only. All
  `/v1` routes 404 while it is off, and also while quota enforcement is off
  (`v1/common.gateway_available`). SPA flag `features.apiKeyGateway` controls
  the setup tab; it is on in `environment.development.ts` (#2603) and off in
  `environment.ts` and `environment.production.ts`. The flag is plumbed like the other app-api feature switches:
  `config.ts`, `app-api-environment.ts`, the `platform.yml` job env, the
  `createMockConfig` test mock and a row in `.github/ACTIONS-REFERENCE.md`.
  It does not go through `scripts/common/load-env.sh`.
- **No new AWS resources and no IAM change.** The spike proved from inside the
  dev app-api task (ECS Exec, task role) that `/anthropic/v1/messages`
  authorizes as `bedrock:InvokeModel` for both JSON and streaming calls, which
  sid `BedrockInvokeModel` already grants, together with
  `bedrock:CallWithBearerToken` for the minted token (finding F2). `global.`
  profile ids are refused by an organization SCP for every principal, the task
  role included; the dev catalog has none (F6).
- No change to the Runtime, the agent, or `inference_api`. This is app-api
  only, which also keeps it clear of the import boundaries.

### 5.10 SPA: "Use with coding tools"

A tab on the API Keys page
(`frontend/ai.client/src/app/settings/pages/api-keys/api-keys.page.ts`) next to
the existing curl, Python and JavaScript examples. It builds every URL from the
same absolute base the page already computes, so no host is named in code. It
is copy only and calls nothing. Content lives in `coding-tool-snippets.ts`;
layout in `coding-tools-setup.component.ts`.

From top to bottom:

1. **Two base URLs** with copy buttons: `<base>` for Anthropic-format tools,
   `<base>/v1` for OpenAI-format tools, OpenCode and Continue.
2. **Notes:** one key per user (D6), so a new key turns off the old one in
   every tool; keys expire after 90 days; coding tools use quota fast, and a
   heavy model such as Opus can spend a day's quota in one session; Claude
   Code's background model stays on Haiku 4.5 because Haiku 5.5 bills 5x
   above 100K prompt tokens.
3. **Step 1, one key file.** Every snippet reads the key from
   `~/.ai-gateway-key` (Claude Code `apiKeyHelper: "cat ..."`, OpenCode
   `{file:...}`, Codex `export GATEWAY_API_KEY="$(cat ...)"`, the SDKs
   `open(...)`). The key is never in a settings file, and a new key means
   editing one file. Cursor, Cline and Continue only take a pasted key, so
   their snippets show `YOUR_API_KEY`.
4. **Step 2, routes and models.** A table of the three formats
   (`/v1/messages` Claude only; `/v1/chat/completions` Claude, GPT and open
   models; `/v1/responses` GPT and Kimi K3, no Claude), the tools that use
   each, and a copyable `curl .../v1/models` that prints the model IDs the
   key's role allows. It says the API tab's Available Models list can include
   models no `/v1` route serves.
5. **Step 3, one tab per tool:** Claude Code, OpenCode, Codex, Cursor, Cline,
   Continue, the Anthropic SDK and the OpenAI SDK. Each tab shows the route,
   whether we ran it live (and which version) or have not, where its settings
   go, the snippet(s), how to check it worked, the snags met in setup, and
   links to the tool's own docs. The live check is the snippet's `testedWith`
   field: only a tool run live against the gateway carries one, and an untested
   tool has `null`. No snippet carries a key or a host.

Per-tool facts the tab carries, each from a live check or the tool's docs:

| Tool | Settings | Check | Snags the tab names |
| --- | --- | --- | --- |
| Claude Code (2.1.112, r6/r7) | `~/.claude/settings.json` or `.claude/settings.local.json`: `apiKeyHelper` + `env` (`ANTHROPIC_BASE_URL=<base>`, no `/v1`; model, Haiku 4.5 pin, discovery, `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1`) | `/status` names the gateway and `apiKeyHelper` | First-run sign-in screen (Claude account / 3rd party / Console) shows before settings apply: pick none, set `hasCompletedOnboarding` to `true` in `~/.claude.json`, start again. `unset ANTHROPIC_API_KEY`. `/v1` in the base gives 404s. |
| OpenCode (1.15.11 live; 2.4.4 read the same file correctly) | `~/.config/opencode/opencode.jsonc` or a project `opencode.json`: the `anthropic` provider with `baseURL=<base>/v1`, plus an `@ai-sdk/openai-compatible` provider with a hand-typed `models` list; key via `{file:}` | `opencode models gateway` | It cannot read `/v1/models` for a custom provider. `whitelist` hides unserved Claude models on 1.x only; 2.x ignores it. Its cost figure uses list prices. Never `OPENCODE_CONFIG` env vars. |
| Codex (0.173, r9) | Profile file `~/.codex/gateway.config.toml`, top-level `model` and `model_provider` before `[model_providers.gateway]` (`wire_api = "responses"`, `env_key`); run `codex --profile gateway` | `/status`, then "Reply with exactly: gateway-ok" | Needs 0.134+, which dropped `[profiles.x]` in `config.toml`. Top-level keys placed under a table are ignored and the ChatGPT sign-in shows. "Model metadata ... not found" is harmless. |
| Cursor (not tested) | Settings > Models: OpenAI key, Override OpenAI Base URL `<base>/v1` | a chat message | Requests go through Cursor's servers first (data handling). Tab completion stays on Cursor's models. |
| Cline, Continue (not tested) | Cline's settings panel (Anthropic `<base>`, OpenAI Compatible `<base>/v1`); `~/.continue/config.yaml` with `apiBase: <base>/v1/` | a chat message | |

When a snippet or a doc link changes, re-check it against the tool's current
docs, and update `testedWith` only after a live run.

Nothing else was needed live for Codex: 0.173 made no websocket attempt and no
`GET /models` call against a custom provider, and its auto-compaction is an
ordinary `POST /v1/responses` (§5.11).

### 5.11 `POST /v1/responses` (PR-8)

The OpenAI Responses API, for Codex CLI: Codex 0.173 refuses
`wire_api = "chat"`, so it cannot use `/v1/chat/completions` at all. A
pass-through to Bedrock's own Responses route (`v1/responses.py`, plumbing
shared with §5.7 in `upstream_openai.py`), served only for rows where
`upstream_openai.serves_responses` holds: **GPT and Kimi K3** (K3.1 too) on
`provider: mantle` or `bedrock-responses`. That is an allow-list, unlike
§5.7's deny-list, because every other open-weight model on Bedrock refuses the
Responses API. **GPT-6.1 Sol and GPT-6.2 Sol call tools here**, though not on
Chat Completions: a Codex coding task passed on both (live check r9), so they
are served and `/v1/models` lists them. Claude is refused 400
`model_not_served` with a message naming `/v1/messages`; an open model that
lacks Responses gets one naming `/v1/chat/completions`. The same guard runs
first (key, rate limit, quota with no tier = 403, retirement, RBAC, open-call
cap).

Hosts: `provider: bedrock-responses` goes to bedrock-runtime's
`/openai/v1/responses`, `provider: mantle` to the model's Mantle base path
(`/openai/v1` for GPT) plus `/responses`.

The body goes up as the client sent it, with these changes only (all measured
on dev Bedrock, 2026-12-02):

| Change | Why |
| --- | --- |
| `model` is the catalog id | as on every route |
| `stream: true`, always | for keepalives and usage, as on the other routes |
| `store: false`, always | Bedrock stores a response by default (`store` omitted reads back as `true`, and `GET /responses/{id}` returns it), under the platform's account. Any caller holding that id could then continue it with `previous_response_id`. Codex already sends `store: false` and the whole conversation in `input`. |
| `previous_response_id` or `conversation` set: 400 before the guard | they name stored state, and nothing is stored |
| Kimi: `web_search*` tools dropped (types logged by name) | Codex sends a `web_search` tool by default; Kimi answers 400 "Tool type 'web_search' is not supported". GPT accepts it, so GPT keeps it. |
| `temperature` / `top_p` dropped when the row lists them unsupported | as §5.7 |

Everything else passes untouched, including what the SDK types do not show:
`include: ["reasoning.encrypted_content"]` and the `reasoning` items Codex
sends back, `client_metadata`, `prompt_cache_key`, `namespace` tools and
`function_call` / `function_call_output` items. Codex's own headers
(`session-id`, `x-codex-*`, `originator`) are not forwarded. Bedrock refuses
`local_shell`, `image_generation` and `code_interpreter` tools and
`background: true` with its own 400, which is relayed.

**Reply.** A stream is relayed byte for byte: bedrock-runtime sends
data-only frames and ends with `data: [DONE]`; Mantle sends `event:` lines
and no `[DONE]`. Each is relayed as sent, plus a `: ping` comment after 15 s
of upstream silence. A stream that stops before `response.completed`,
`response.incomplete` or `response.failed`, and any frame naming an ARN,
ends in a gateway `response.failed` event instead. A non-streamed request is
streamed upstream and answered with the terminal event's `response` object
(an incomplete response is a 200 with `status: "incomplete"`) behind `\n`
keepalives, as §5.8 describes; `response.failed` becomes an OpenAI error body.

**Usage.** `response.usage` on the terminal event: `input_tokens` includes
`input_tokens_details.cached_tokens` and `cache_write_tokens`, so the §5.7
tracker's rules apply with Responses field names. The `C#` row carries
`apiSurface: "v1-responses"`; prefix fingerprints hash `tools`,
`instructions` and `input`. Caching works through Codex on every served row:
Codex sends a per-session `prompt_cache_key`, the first call writes ~10k
tokens and later calls read them (Kimi K3 too, which needed explicit cache
options on the web path).

**Codex compaction.** With a custom provider, Codex compacts with an ordinary
`POST /v1/responses` (`request_kind: compaction` in its own metadata), not
OpenAI's `/responses/compact`, so it needs no extra route.

Fixtures from live check r9, replayed by `tests/routes/v1/test_responses.py`:
`codex_responses_request_turn3.json` (a real Codex body, long strings cut),
`bedrock_runtime_gpt55_responses_tool_stream.sse`,
`bedrock_runtime_kimi_k3_responses_stream.sse` and
`mantle_gpt54_responses_stream.sse` (every frame kept; only the
`response.tools` echo trimmed).

## 6. Plan

| PR | Content | Size |
| --- | --- | --- |
| PR-0 | **Done 2026-11-30. Findings: [`api-key-coding-tool-gateway-spike.md`](api-key-coding-tool-gateway-spike.md); fixture: `backend/tests/fixtures/bedrock_anthropic_messages_tool_stream.sse`.** Spike, dev only. From the app-api task role in dev, call `/anthropic/v1/messages` with a minted token. Record: which header form the route accepts (`x-api-key` vs `Authorization`), which IAM action it evaluates, whether the stream carries `ping`, the exact error bodies for a rejected `anthropic-beta` value and for `context_management`, the usage fields on a cache-hit turn, which model-id forms it accepts (`us.` / `global.`), and whether a 5 MB body survives CloudFront. Capture one real tool-using stream as a test fixture. Findings go back into this spec. | 0.5 day |
| PR-1 | **Done, #2591.** Extract `authorize_api_key_call()`; `api_converse` uses it. Commit 1: pure extraction, no behavior change, existing tests unchanged except patch targets. Commit 2: close the no-tier hole on api-converse (403), D1. | 1 day |
| PR-2 | **Done, #2592.** Flag, credential headers, `/v1/messages` pass-through, `/v1/models`, cost recording, ping keepalive, per-key stream cap, and the `/v1` rate-limit setting (was PR-6). Fail-closed quota (D1) landed in PR-1. | 2–3 days |
| PR-3 | **Done, #2593; review r3 fixes #2600.** `/v1/messages/count_tokens`. | 0.5 day |
| PR-4 | **Done, #2597; review r4 fixes #2602** (non-streamed keepalive, `context_length_exceeded`, late system messages). `/v1/chat/completions`: OpenAI → Anthropic translation, **Claude only** (§5.7). | 3–4 days |
| PR-7 | **Done, #2669; GPT camelCase fix #2672.** `/v1/chat/completions` pass-through for open-weight and GPT rows (`upstream_openai.py`), `/v1/models` lists them (§5.6, §5.7). | 1 PR |
| PR-8 | **Done, #2678.** `/v1/responses` pass-through for GPT and Kimi K3 (`v1/responses.py`), for Codex CLI, and a Codex snippet on the SPA tab (§5.10, §5.11). | 1 PR |
| PR-5 | **Done, #2594; review r3 fixes #2595; per-tool guides #2681.** SPA tab and user docs. | 1 day |
| PR-6 | Folded into PR-2. | — |
| — | **Done, #2603:** `features.apiKeyGateway` on in `environment.development.ts`. **Done, #2638:** Claude Code 2.1.112 fixes from live check r6 (`metadata.user_id` hash, `BEDROCK_REFUSED_BETAS`, count_tokens auth cache). | — |

About two weeks of work for one developer. PR-2 alone makes Claude Code,
Cline and the `anthropic` SDK work, so it can ship to dev on its own.

## 7. Testing

- **Real captures over typed fixtures.** The TUI's agent-stream dialect passed
  87 type-derived tests and still broke on the first real stream. Replay
  PR-0's captured Bedrock stream through `/v1/messages`. Then assert the frames
  arrive unmodified, the cost row matches the usage in the capture, and a
  `ping` appears across an artificial 20-second gap.
- **Official SDKs as the contract.** Dev-dependency tests point the `anthropic`
  and `openai` Python SDKs at the app through an ASGI transport, with Bedrock
  mocked. They run non-streaming, streaming, a tool call and a tool result
  round trip. The SDKs' own parsers are the strictest check that our shapes are
  right.
- **Guard parity.** PR-1's first commit changes no existing assertion. Its
  second commit changes only the no-tier assertion on api-converse (pass
  becomes 403). A property test runs the same refusal cases through all three
  routes and checks they agree on the status code. A user with no quota tier
  gets 403 on every API-key route, api-converse included.
- **Security.** A `Bearer` JWT is rejected and never decoded. The client's
  `Authorization` and `x-api-key` never appear on the upstream request. The
  minted token never appears in a response body, a header or a log record.
  A key in both headers with different values gets 401.
- **Cost.** A two-turn conversation writes two `C#` rows, and the second shows
  `cacheReadInputTokens > 0`. A client disconnect after `message_start` still
  writes a row.
- **Live, in dev, as run (live checks r6 to r9, 2026-12-01 to 2026-12-02):**
  Claude Code 2.1.112 on `/v1/messages` and `count_tokens`; OpenCode 1.15.11
  on `/v1/messages` and on `/v1/chat/completions` with the open and GPT rows;
  Codex 0.173 on `/v1/responses` with GPT and Kimi K3; the `anthropic` and
  `openai` Python SDKs. Cline, Continue and Cursor were **not** run. The
  refusal paths (a role that cannot use the model, a user with no tier, a
  user over quota) are covered by unit tests only.
- **Planned live set:** one tool-using Claude Code task, one streamed OpenAI SDK
  tool call, and Cline against both routes. For `/v1/chat/completions`, the
  route ran in-process against dev Bedrock with the `openai` SDK
  (2026-11-30; key, quota, RBAC and the cost store stubbed): a streamed tool
  call on `claude-haiku-4-5` (alias rewritten), a non-streamed tool-result
  round trip on Sonnet 4.6, a Bedrock 400 in OpenAI's shape, a cache read on
  the second of two identical turns (7,225 of 7,228), the fourth-breakpoint
  read in §5.7, and `temperature` / `top_p` on all 7 dev Claude ids.

## 8. Decisions needed

| # | Question | Recommendation |
| --- | --- | --- |
| D1 | Should API-key routes refuse a user with no quota tier? | **Decided 2026-11-19, widened 2026-11-30: yes, on every key route, api-converse included.** Quota is always enforced; a no-tier user gets 403. PR-1 commit 2 closes the api-converse hole. |
| D2 | `/v1` rate limit default | **Built as 120/min** (`v1/common.py`, `DEFAULT_RATE_LIMIT_PER_MINUTE`), overridable with the app-api env var `API_KEY_GATEWAY_RATE_LIMIT_PER_MINUTE`, which has no CDK plumbing yet. Still to measure under real coding traffic. |
| D3 | Can every key holder use `/v1`, or only a role permission? | **Built as recommended: every key holder.** Model grants and quota already gate it, and a second permission is one more thing an admin can misconfigure. |
| D4 | One-hour cache writes (`cache_creation.ephemeral_1h_input_tokens`) cost 2× input, not 1.25× | **Decided 2026-11-30: price 1h writes at 2× from the usage field; no follow-up.** The calculator already has the rate (`LONG_TTL_CACHE_WRITE_MULTIPLIER`, `costs/calculator.py:20`); PR-2 passes the exact 1h count from usage as a small explicit input instead of the agent's `long_ttl_static_prefix_tokens` heuristic. |
| D5 | Show Claude thinking to OpenAI clients? | No, not in v1 (§5.7) |
| D6 | Multiple named keys per user? | **Decided 2026-11-19: no.** One key per user, used in every tool. |

## 9. Out of scope and alternatives rejected

- **Claude on `/v1/responses`.** Claude Code covers Claude on
  `/v1/messages`, and Codex is the only Responses client in scope. A Claude
  model there is a 400 naming `/v1/messages` (§5.11). Serving it would need a
  Responses-to-Anthropic translator.
- **Open-weight models other than Kimi K3 on `/v1/responses`.** Bedrock
  refuses the Responses API for them ("does not support the '/v1/responses'
  API"); they stay on `/v1/chat/completions`. gpt-oss answers Responses on
  Mantle but has no catalog row.
- **Open-weight and GPT models in Claude Code.** Claude Code speaks only
  Anthropic Messages, and Bedrock's Anthropic route refuses these models
  (Mantle's `/anthropic/v1/messages` answers "does not support"). Serving them
  there would need an Anthropic-to-OpenAI translator, the reverse of
  `openai_translate.py`. Not planned; Claude Code stays Claude-only.
- **Qwen3 Coder 480B.** Its streamed tool-call JSON loses its closing `}` in
  about 1 call in 3, and the next turn is then a 400; Qwen3 Coder Next does not
  do this. Offer Next; no repair code.
- **Embeddings** (`/v1/embeddings`).
- **Exposing Bedrock's own InvokeModel paths** (`/model/{id}/invoke-with-response-stream`,
  `CLAUDE_CODE_USE_BEDROCK=1` with `ANTHROPIC_BEDROCK_BASE_URL`). Rejected:
  Claude Code then sends only Bedrock's feature subset, the binary
  `application/vnd.amazon.eventstream` body must be relayed byte for byte, and
  few tools besides Claude Code speak that format.
- **A LiteLLM sidecar.** It speaks both formats already, but it brings its own
  key store and budget system. We would have to wire our keys, RBAC, quotas
  and cost rows into its auth hook, which is about as much work as §5.4 and
  §5.7. We would also run and patch a second service.
- **Changing `/chat/api-converse`.** Existing scripts depend on its shape. It
  keeps working and gains only the shared guard.

## 10. Done, and still open

**Done (merged into `develop`, live in dev):** the shared guard and the
no-tier 403 on every API-key route (#2591); `/v1/messages`, `/v1/models`
(#2592); `/v1/messages/count_tokens` (#2593, #2600); `/v1/chat/completions`
for Claude (#2597, #2602) and for open-weight and GPT rows (#2669, #2672);
`/v1/responses` for Codex with GPT and Kimi K3 (#2678); Claude Code 2.1.112
compatibility (#2638); the "Use with coding tools" tab and its per-tool guides
(#2594, #2595, #2681); the SPA flag on in development (#2603). The PR-0
findings are in [the spike doc](api-key-coding-tool-gateway-spike.md) (#2590).

**Still open before production** (tracked in the GitHub issue "Coding-tool
gateway: prod rollout"):

- Check that production's catalog model ids match the ids the gateway and the
  tab's snippets assume, and add the open-weight and GPT rows to production's
  catalog.
- Tune the Bedrock overload (5xx) alarm for gateway traffic, which is bursty
  and long-running.
- A deploy replaces the app-api tasks and cuts off in-flight coding streams;
  decide whether that is acceptable.
- Run the clients not yet tested live: Cursor, Cline, Continue, and Posit
  Assistant (the client #1733 asked for).
- Run the refusal paths live: a role that cannot use the model, a user with no
  tier, a user over quota. They are unit-tested only.
- GLM-5.3 needs model access enabled on the AWS account (403 "not available
  for this account" in dev).
- Then set `CDK_API_KEY_GATEWAY_ENABLED=true` on the production GitHub
  environment and turn on `features.apiKeyGateway` in
  `environment.production.ts`.

**Not planned:** see §9. `/chat/api-converse` is unchanged and still sends no
keepalive, so a call that stays silent for 60 seconds there is cut by
CloudFront or the ALB; the `/v1` routes send one every 15 s.
