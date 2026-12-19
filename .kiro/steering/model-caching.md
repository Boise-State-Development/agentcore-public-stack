---
inclusion: fileMatch
fileMatchPattern: ["frontend/ai.client/src/app/admin/manage-models/models/curated-models.ts", "frontend/ai.client/src/app/admin/manage-models/models/managed-model.model.ts", "backend/src/apis/shared/models/managed_models.py", "backend/src/apis/shared/models/bedrock_responses.py", "backend/src/apis/shared/models/mantle.py", "backend/src/apis/shared/models/usage_normalization.py", "backend/src/apis/shared/observability/prompt_cache.py", "backend/src/agents/main_agent/core/model_config.py", "backend/src/agents/main_agent/core/agent_factory.py"]
---

# Prompt caching when adding a model or provider

Every model needs a caching decision, and it has to be right in two places: what
we send (request wiring) and how cached tokens are priced (the catalog row). Getting
the pricing wrong is silent. A model that caches but has no cache-read rate prices
every cached token at $0.00 while AWS bills it, and on a warm conversation most input
tokens are cached. This has happened twice (Mantle GPT-5.4 in #963; direct OpenAI and
Gemini in #642).

## How caching works per provider

`caching_enabled` is one platform-wide flag. It changes requests only on Bedrock
Converse. See the comment on `ModelConfig.caching_enabled` in
`backend/src/agents/main_agent/core/model_config.py`.

| Provider | What we send | Rules live in |
|---|---|---|
| `bedrock` (Converse) | `CacheConfig` cachePoints when `caching_enabled` | `ModelConfig.to_bedrock_config` |
| `bedrock-responses` | Per-model: explicit controls, a developer-message system prompt, or nothing | `EXPLICIT_CACHE_REQUIRED_MODELS` (`apis/shared/observability/prompt_cache.py`), `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES` (`apis/shared/models/bedrock_responses.py`) |
| `mantle`, `openai`, `gemini` | Nothing. These cache implicitly, on the provider's side, where the model supports it | — |

Usage from every provider except Converse is "inclusive": `inputTokens` includes the
cached tokens. `usage_normalized` (`apis/shared/models/usage_normalization.py`)
subtracts them so the buckets are separate. Every non-Converse Strands model must be
built through it, or cached tokens are counted twice.

## Checklist for a new model

1. **Find out whether it caches.** Read the model card's feature table, then check
   the Price List for a cache-read SKU (method at the top of `curated-models.ts`).
   The two can disagree: Gemma 4's card claims implicit caching, but it has no
   cache-read SKU and a live probe read 0 cached tokens.
2. **Measure it if there is any doubt.** Send the same ~3,000-token prompt twice and
   read `cacheReadInputTokens` on the second call. On `bedrock-responses`, also
   compare implicit against explicit controls: explicit cost 57% more on GPT-5.6 and
   23% more on Kimi K3.1, but Kimi K3 caches only in explicit mode.
3. **Set the catalog row** (`curated-models.ts`, or the admin form):
   - Caches: `supportsCaching: true`, a cache-read rate, and a cache-write rate.
     A write rate of `0` is correct when there is no write SKU (GPT-5.4, Grok).
     Do not assume the 0.1x read ratio; Grok 4.6 is 0.25x and Claude Fable 5.1 is
     0.025x.
   - Does not cache: `supportsCaching: false` and no cache rates.
   - Has no cache-read SKU but reports cached tokens anyway: `supportsCaching:
     true` with the read rate equal to the input rate, so those tokens are billed
     in full rather than at $0.00.
4. **Add request wiring only if a measurement says it pays.** On
   `bedrock-responses`, add the model to `EXPLICIT_CACHE_REQUIRED_MODELS` or
   `DEVELOPER_MESSAGE_SYSTEM_PROMPT_FAMILIES`. Match ids exactly, after any
   inference-profile prefix (`us.`, `global.`): `moonshotai.kimi-k3` must not
   match `moonshotai.kimi-k3.1` (#2098).
5. **Write down the evidence** in a comment on the row: the sources for the rates,
   and the measurement if you ran one.

`curated-caching.spec.ts` fails if a curated row caches without both rates, carries
rates while caching is off, or is on an always-caching provider with caching off.

## Checklist for a new provider

1. Add it to `CACHING_CAPABLE_PROVIDERS` in `managed-model.model.ts` if any of its
   models cache, so admins can enter cache rates. Add it to
   `CACHING_DEFAULT_PROVIDERS` or `CACHING_FORCED_PROVIDERS` only if caching is on
   for every model, and mirror those two in `managed_models.py`
   (`test_caching_provider_contract.py` checks they match).
2. Find out whether its usage is inclusive or separate, using the real SDK, and wrap
   the Strands model in `usage_normalized` if it is inclusive. Add a contract test
   like the ones in `backend/tests/shared/test_usage_normalization.py`.
3. Add a row to the table above and to the comment on `ModelConfig.caching_enabled`.
