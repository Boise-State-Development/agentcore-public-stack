# Changelog

All notable changes to this project are documented in this file. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

For narrative release notes written for operators and product owners, see [RELEASE_NOTES.md](RELEASE_NOTES.md).

## [Unreleased]

### 🏗️ Infrastructure
- **A deploy of 2.0.0 or later stops while an agent is still on the classic knowledge base engine.** The platform, backend and frontend deploys each check first and change nothing. On 1.x the check only warns in the log with how many are left. `SKIP_CLASSIC_KB_CHECK=true` skips it (#3009)

## [1.47.0] - 2026-12-31

An operator can move every classic knowledge base to managed in one pass, and the classic engine is deprecated, with removal in 2.0.0. Administrators see what each Agent costs, a turn stops when earlier messages can't be read, and the stack uses about 30 fewer CloudFormation resources. One new flag, off by default (in development): `COMPACTION_SETTINGS_ENABLED`. No default changes, backfills or required manual steps.

### 🚀 Added
- **Move every classic knowledge base in one go:** `backend/scripts/migrate_classic_knowledge_bases.py` reports which agents still use the classic (S3 Vectors) pipeline and, with `--apply`, queues them for the existing upgrade worker. It writes nothing by default and refuses to queue while `CDK_MANAGED_KB_MIGRATION_ENABLED` is off in the deployment (#2969, #2970)
- **Finish deleting documents that came back:** `backend/scripts/cleanup_resurrected_doc_rows.py` reports documents a late status write brought back after their owner deleted them and, with `--apply`, removes their searchable text and their leftover row. Run it after this release is deployed (#2991, #2992)
- **An Agents tab on the admin Costs page:** turns, cost, cost per turn, waste and tool error rate for each Agent, with its daily cost. Shown where the release ledger is on (`GET /admin/costs/agents`) (#2955, #2956, #2959, #2960)
- **Choose when conversations are summarized** (in development, default off: `COMPACTION_SETTINGS_ENABLED` / `CDK_COMPACTION_SETTINGS_ENABLED`, `features.compactionSettings`): a Compaction tab for administrators, a Sooner, Standard or Later choice for users, cost per level on the release ledger, and a per-conversation opt-in past a model's long-prompt price line (#2950, #2952, #2958, #2962, #2972, #2983, #2996)
- **Long-context window on models** (`longContextMaxInputTokens`), an optional field on the model form. It has no effect while the compaction settings are off (#2982, #2983)
- **One task list for personal assistants and standing threads**, on the web and the iPhone, with files on tasks (`/tasks` routes; only where those features are on) (#2926, #2927)
- **A personal assistant says hello when setup ends**, so its chat is open at once (`POST /assistant/thread`; only where personal assistants are on) (#2965, #2966)
- `backend/scripts/turn_cost_distribution.py` reports what a turn and a conversation cost, from exported cost rows (#2967, #2968)
- `backend/scripts/probe_bedrock_count_tokens.py` checks which Claude models Bedrock will count tokens for (#2946)

### ⚠️ Changed
- **IAM policies are stored on their roles instead of as separate CloudFormation resources.** Permissions are the same. The stack drops from 489 to 455 of CloudFormation's 500 resources with every flag on, and from 438 to 408 with the shipped defaults. The app-api and Runtime roles keep separate policies, which are too large to move safely. The next platform deploy updates about 34 roles and needs no action (#2980, #2981)
- **`CDK_MANAGED_KB_NEW_DEFAULT` now defaults to off in AWS regions without Bedrock Managed Knowledge Bases** (for example `us-east-2`, `ca-central-1`, `ap-southeast-1`), and synth prints a warning. An explicit value still wins. Deployments in the supported regions are unaffected (#2969, #2970)
- **The knowledge-base documents bucket no longer allows `http://localhost:4200` on its own.** Every deploy used to add it, whatever the settings said. To upload documents from a local SPA against a deployed environment, list it in `CDK_CORS_ORIGINS`, as the other buckets already require. A deployment without a custom domain still gets its CloudFront address allowed (#2978, #2979)
- **Every quota tier is monthly.** The daily period never blocked or warned. A tier stored as Daily is now read as monthly and **starts enforcing its monthly limit**. The admin API refuses `periodType: "daily"` with a 422 (#2947, #2948)
- **The base system prompt tells the assistant it can't generate images**, and to draw with code where a code tool is on. Each conversation on the default prompt writes its prompt cache once more (#1306, #2923)
- A backend deploy fails when it can't look up a Lambda's name for any reason but "not published yet". It used to skip that Lambda and report success (#2985, #2986)

### ⏳ Deprecated
- **The classic (S3 Vectors) knowledge base engine, including the `rag-ingestion` Lambda.** It keeps working through 1.x and will be removed in 2.0.0, whose deploy will stop if any knowledge base is still on it. New knowledge bases are already managed by default. To move the existing ones, set `CDK_MANAGED_KB_MIGRATION_ENABLED=true` and follow [Before 2.0.0](docs-site/src/content/docs/features/rag.md#before-200). `cdk synth` now warns when `CDK_MANAGED_KB_NEW_DEFAULT=false` keeps creating classic ones. AWS doesn't offer managed knowledge bases in every region; in the others, stay on 1.x until it does (#2997, #2998)
- **One SSM parameter per table, bucket and function name.** 53 parameters under `/{prefix}/` are replaced by two JSON ones, `/{prefix}/deploy/targets` and `/{prefix}/data/resources`, where the key is the old path without the prefix. Both are published in this release and the stack's own scripts read either, so nothing breaks. The next release stops publishing the old ones by default. If you have scripts of your own that read them, see [the upgrade guide](docs-site/src/content/docs/deployment/upgrade.md) for the list. `CDK_LEGACY_SSM_PARAMETERS=false` drops them now (#2985, #2986)

### 🐛 Fixed
- **A turn stops when the conversation's earlier messages can't be read.** It used to answer as if the conversation were new and write over its saved state. Opening the conversation answers 503, and sharing, forking and rewinding fail instead of treating it as empty (#2933, #2934)
- **The context meter shows its breakdown again on current Claude models**, as estimates. Bedrock doesn't count tokens for any Claude newer than Sonnet 4.6 (#2945, #2946)
- **A tool that fails is reported as failed**, not as one to enable, and the assistant no longer links to a drawing with a path that doesn't open (#1306, #2923)
- **A project file is no longer refused with "try again" when trying again can't help.** Where managed knowledge bases are off, the message now says so (#2969, #2970)
- **A knowledge base upgrade stops at once when an original file is missing from storage.** It names the documents and stays on classic. Before, it retried for about two hours and gave no useful reason. The bulk script reports these as `missing_files` and never queues them (#2977, #2984)
- **Retrying a failed knowledge base upgrade starts with fresh limits.** One that failed by running out of re-sends or waiting time failed again on the retry's first check, whatever had been fixed since (#2987, #2988)
- **A document deleted while it is still processing stays deleted.** On the classic pipeline, the last status update recreated a hidden, `complete` record, so an agent could still answer from the deleted text and the owner had nothing to remove. Processing now stops and removes any text it had stored (#2991, #2992)
- **A synced document that got shorter no longer ends up `failed`.** Removing its leftover text needed an import that did not exist and a permission the ingestion Lambda did not have. The permission needs a platform deploy (#2991, #2992)
- **A standing thread's move to a new day no longer logs an access error when the user wrote nothing the day before.** Reading the closed day tried to create a Memory record for it, which the scheduled-runs worker may not do. The read now writes nothing (#2989, #2990)
- **A finished task posts its result when another connector's sign-in has lapsed.** It used to post that it was waiting (#2928, #2929)
- **Posts that wait on the user read like the other posts in a thread**, and the iPhone app shows attached images as pictures (#2935, #2936)
- **A personal assistant's thread goes by the assistant's name**, not its schedule's (#2973, #2974)
- The conversation archive backfill no longer skips conversations whose cost rows share a message (#2941, #2942)
- The smoke run stops on a quota refusal instead of publishing a failed run, and the eval users have a standing quota (#2122)

### 🗑️ Removed
- **The deploy-time Lambda that rewrote the documents bucket's CORS rules.** CDK sets them on the bucket directly, which frees 5 of the stack's 500 CloudFormation resources (#2978, #2979)
- **The daily quota period**, on tiers and overrides (#2947, #2948)

### 📦 Dependencies
- Backend: `strands-agents` and `strands-agents[bidi]` 1.70.0 → 1.71.0 (also in the scheduled-runs Lambda requirements). An agent's MCP tool list stays fixed for its life: 1.71.0 would otherwise swap tools in mid-conversation, which re-writes the cached prompt (#2937, #2938)

### 📚 Docs
- Designs, not built: tool search for personal assistants (#2924, #2925), dollar ceilings per response and per conversation (#2943, #2944), and the self-hosted decision model on Strands Decider v2 (#2939, #2940)
- The account tools flag is documented, and several flag lines say where each flag is on (#2953, #2954)

## [1.46.0] - 2026-12-22

Claude Opus 5.6 and Sonnet 5.6 are curated, and long conversations and structured extraction work on both. Custom connectors can send the client secret in the request body, which Smartsheet needs. Long-term memory is labelled as coming from earlier conversations, so Sonnet 5.6 opens an attached file instead of answering from a saved fact. app-api no longer builds a boto3 session each time a conversation is opened. Strands Agents moves to 1.70.0. The container images are patched: the document ingestion image goes from 6 critical and 283 high-severity findings to none, and text from PDF tables now reaches the knowledge base. No feature flags added, re-defaulted or retired. No backfills, new tables, GSIs or CDK resources; no required manual step.

### 🚀 Added
- **Claude Opus 5.6 and Sonnet 5.6** in the curated Bedrock catalog, at the 5.5 rates and not featured. Opus 5.6 is an AWS covered model: it is added disabled, always marked "Kept for review", and runs only in an account whose Bedrock data-retention mode is `aws_review` (#2908, #2909)
- **Custom connectors can choose how the client secret is sent:** a **Client authentication method** on the connector form (`client_authentication_method` on `/admin/oauth-providers`), passed to AgentCore Identity as `clientAuthenticationMethod`. Vendors whose token endpoint accepts only `client_secret_post`, such as Smartsheet, refused AgentCore's default Basic header. Unset, a connector sends what it did before (#2906, #2907)

### 🐛 Fixed
- **Long conversations no longer fail on Claude Opus 5.6 and Sonnet 5.6.** Both refuse a request whose history changed ahead of an earlier thinking block, which is what compaction does. They now get the `drop_block` setting the 5.5 models already send. Structured extraction also works on both (#2908, #2909)
- **Claude Sonnet 5.6 opens an attached file instead of answering from long-term memory.** Retrieved memory now starts with a line saying it was saved from earlier conversations. Before, a saved fact about an earlier copy of a file read as a description of the one just attached (#2910, #2911)
- **A request over the model's image or document count is not met by trimming the conversation.** Strands 1.70.0 reports Bedrock's "too many images and documents" errors as context overflow, which would drop the oldest turns and retry. They end the turn with a message saying to attach fewer files (#2902, #2903)
- **A request the model declines still reloads with our notice.** Strands 1.70.0 replaces a refused answer with its own "stopped by a safety filter" placeholder before it is saved; the placeholder is swapped for the notice the live stream shows. A refused partial answer is no longer kept in the conversation (#2902, #2903)

- **Tables in PDFs reach the knowledge base.** Document ingestion dropped their contents, and most cells of Markdown tables. Applies to files ingested from now on; existing documents keep their old chunks until uploaded again. A leading `---` block (title, owner, dates) in Markdown and text files is kept as a paragraph (#2920, #2921)

### 🔒 Security
- **Critical findings cleared in three images:** `rag-ingestion` (Pillow, certifi), `app-api` and `inference-api` (Python base image: Python 3.13.18, OpenSSL 3.5.10, perl-base) (#2914, #2915)
- **High-severity findings in `rag-ingestion`: 283 → 0**, through patched OS and Python packages and the docling and transformers upgrades. All eight Lambda images move to the current `lambda/python:3.12` base; the other seven go from 224 in that base to 30 (#2918, #2919, #2920, #2921)

### ⚡ Performance
- **Opening, rewinding, forking or sharing a conversation no longer builds a new boto3 session and four clients.** The four app-api Memory session managers use the process-wide session, as the turn path does. In an offline benchmark, one construction fell from 84 ms of CPU and ~43,000 garbage objects to 16 µs and 12. Fork and share copies keep their write pacing and extraction skip to themselves (#2893, #2894)

### 📦 Dependencies
- Backend: `strands-agents` and `strands-agents[bidi]` 1.69.0 → 1.70.0 (also in the scheduled-runs Lambda requirements). No existing golden Bedrock request changed. Our GPT-6.2/6.3 system-prompt mover stays the only one, so GPT conversations keep their cached prefix (#2902, #2903)

- `rag-ingestion`: `docling` 2.81.0 → 2.159.1, `docling-core` 2.70.2 → 2.110.0, `transformers` 4.57.6 → 5.27.1, `pillow` 12.1.1 → 13.0.0, `certifi` 2026.2.25 → 2026.10.19, `urllib3` 2.6.3 → 2.8.1, `lxml` 6.0.2 → 6.2.1; `opencv-python` replaced by `opencv-python-headless`. `requirements.lock` has the full list (#2915, #2919, #2921)
- `rag-ingestion` no longer ships 18 GPU packages it can't use; the image goes from 8.41 GB to 3.29 GB unpacked (#2916, #2917)
- Base images: `python:3.13-slim` `739e7213` → `608ead88`; `lambda/python:3.12` `745b0eb8` → `ac81fb44` (#2915, #2919)

### 🔧 CI/CD
- Frontend unit tests refuse a real `fetch`, not only a real `XMLHttpRequest`. `HttpClient` uses `fetch` since Angular 22, so a spec without the testing backend could open a socket and fail the run from a late console message (#2913)
- The iOS test job boots its simulator before the build, with a time limit and one retry, so a simulator that never comes up no longer fails the job after a 15-minute wait (#2913)

### 📚 Docs
- Admin docs: how to pick a connector's client authentication method (`admin/connectors.md`) (#2907)
- Scoping note for tagging Bedrock calls with `requestMetadata`; the decision is to wait (`docs/kaizen/scoping/bedrock-request-metadata.md`) (#2904, #2905)

## [1.45.0] - 2026-12-19

Admins can suspend a user's API access, which refuses that user's API keys at once on `/chat/api-converse` and the `/v1` coding-tool gateway. Kimi K3 and K3.1 work again for users with the Gmail connector, in chat and through the gateway. Gemini cached tokens are no longer counted twice, and admins can enter cache prices for direct OpenAI and Gemini models. Grok 4.6, Grok 4.3 and Gemma 4 31B are curated on Mantle. The Connectors page speaks of connectors only. The API Keys page is redesigned, and on any settings page the settings menu takes the sidebar's place, as the admin console's does. The coding-tool gateway's tab is on in our prod SPA; the flag is still off by default. No new tables, GSIs, backfills, CDK resources or flags.

### 🚀 Added
- **Admins can suspend a user's API access:** `POST /admin/users/{id}/suspend` and `/unsuspend` (`admin.users` scope), with **Suspend API access** / **Unsuspend** on the admin user detail page. A suspended owner's API key is refused with 403 `account_suspended` on `/chat/api-converse` and every `/v1` route; the key is kept, so unsuspending brings it back. Audited as `user.suspended` / `user.unsuspended` (#797, #2885)
- **Grok 4.6 and Grok 4.3** in the curated catalog on Mantle (`xai.grok-4.6`, `xai.grok-4.3`), caching on with their own cache-read rates and a cache-write rate of 0 (#642, #2873)
- **Gemma 4 31B** in the curated catalog on Mantle (`google.gemma-4-31b`), caching off: no cache-read SKU and a live probe read 0 cached tokens (#642, #2873)

### ✨ Improved
- **Customize › Connectors speaks of connectors only:** no tool names, tool counts or link to Tools. A connected connector with none of its tools on reads "Connected, turned off" with a **Turn on** button, as in the iOS app (#2883, #2884)
- **The API Keys settings page is redesigned:** a key card with status, the 90-day lifetime and last use, then three tabs (Get started, Coding tools, API examples). Get started ticks its last step off when the key's first request arrives; rotate and delete confirm in the shared dialog (#2899, #2900)
- **The settings menu replaces the sidebar's chat list on any `/settings` page** (`data.chrome: 'settings'`), and the page uses the whole content area. Below `lg` the settings page has its own bar that opens the sidebar (#2899, #2900)
- **Admins can enter cache prices for direct OpenAI and Gemini models;** the model form hid the caching block for both, so their cached tokens priced at $0. The form's caching hint now depends on the provider (#642, #2873)
- A spec fails when a curated model caches without both cache rates, carries rates with caching off, or has caching off on a provider that always caches (#642, #2873)

### ⚠️ Changed
- **`features.apiKeyGateway` is on in the production SPA build** (our prod). `API_KEY_GATEWAY_ENABLED` is still off by default; the `/v1` routes need `CDK_API_KEY_GATEWAY_ENABLED=true` on the environment (#2695, #2882)

### 🐛 Fixed
- **Kimi K3 and K3.1 turns no longer fail for users whose tools carry a nested string `format` Kimi refuses** (the Gmail connector's `format: "byte"` on five tools ended every turn with "The task request was rejected by the target"). Refused formats are dropped for the `moonshotai.kimi-k3` family only, copy-on-write and byte-stable (#2874, #2875)
- **The coding-tool gateway strips the same formats** for Kimi K3 and K3.1 on `/v1/chat/completions` and `/v1/responses`; GPT and Kimi K2.5 tools go upstream unchanged (#2874, #2876)
- **Gemini cached tokens are no longer counted twice.** `prompt_token_count` includes them and Strands also reports them as cache reads; `GeminiModel` now gets the same usage normalization as the OpenAI models (#642, #2873)
- **Sign-in keeps a user's stored status;** every sign-in used to write `ACTIVE` (#797, #2885)

### 🔧 CI/CD
- Tests pin that an MCP App only receives the tool arguments the model wrote, even when a `BeforeToolCallEvent` hook replaces the tool's input, and that a `ui://` resource never reaches the model (#2886, #2887)
- A contract test runs the real Gemini SDK usage types, so a Strands change that starts subtracting cached tokens upstream fails loudly (#2873)

### 📚 Docs
- Bedrock smart routing design spec (`docs/specs/bedrock-smart-routing.md`) (#2896)
- Model caching checklist for adding a model or provider (`.kiro/steering/model-caching.md`); `ModelConfig.caching_enabled` documents what it does on each provider (#642, #2873)
- Admin docs: suspending API access (`admin/users.md`, the audit table, `features/api-keys.md`) (#2885)
- 2026-12-11 spec-sync rows applied; weekly kaizen research and review and the efficiency review for 2026-12-18, with the Strands 1.70.0 readout (#2889, #2890, #2891, #2892)

## [1.44.0] - 2026-12-14

New knowledge bases are born managed by default (`CDK_MANAGED_KB_NEW_DEFAULT` now defaults on; `=false` opts out), which also lets Project Files work on deployments that never set it. Claude Fable 5.2 is curated, added disabled, and models whose provider keeps conversations for review now carry a notice that admins acknowledge and users confirm before a turn runs. Chat accepts AVIF images, converted at upload. `run_code` can hand back a `.zip`. `toolConfig` is sent in tool-name order. Saved workflows (in development) lock the chat box until a locked workflow starts, always share their Agents, and name their links from a real title. No new tables, GSIs, backfills, CDK resources or flags.

### 🚀 Added
- **Claude Fable 5.2** in the curated catalog (`global.anthropic.claude-fable-5-2`), added **disabled**: AWS serves it only to accounts in `aws_review` data-retention mode (#2083, #2848)
- **Provider-review data handling on model rows** (`dataHandling: standard | provider_review`, editable `dataHandlingNotice`). Covered models are always `provider_review`; enabling one needs `acknowledgeDataHandling: true` (409 without) and is audited as `managed_model.provider_review_enabled`; such a model can't be the catalog default or a retirement successor (#2083)
- **Users confirm a provider-review model's notice** in the picker or Settings → Chat Preferences, stored on its own `MODEL_NOTICES` item via `GET`/`POST /users/me/settings/model-notices`; every turn path (chat, Agents, project harness, scheduled runs, API keys) refuses an unconfirmed one with `stream_error` `model_notice_required` or a 409 (#2083)
- **AVIF images as chat attachments** (SPA and terminal client). app-api stores a PNG/JPEG/WebP copy at upload and the model only ever sees the copy; an AVIF that can't be converted is refused (#2869, #2870)
- **`run_code` saves a `.zip` written under `outputs/`** with a download card, e.g. a skill bundle ready to import. Download only; `.zip` is still not an upload type (#2871, #2872)

### ✨ Improved
- **`toolConfig` goes to the model in tool-name order** (Strands `sort_tools=True`), so a server or builder reorder can no longer re-write the cached prefix (#2846, #2847)
- **GPT-6.3 Astra caches its system prompt** over Bedrock Responses, moved into a leading `developer` message as GPT-6.2's already is (#2849, #2850)
- **Saved workflows, in development:** the chat box stays off until a workflow that locks its start is started or cancelled; the setting is renamed "Lock the start" (#2863, #2868)
- **Saved workflows, in development:** Share always shares the workflow's shareable Agents at Can use, and says so before anyone is added (#2862, #2865)
- The memory maintenance planner refuses a maintenance model that rejects forced `tool_choice` with a 503 naming `MEMORY_MAINTENANCE_MODEL_ID` (#2083)
- Compaction quality harness can screen Claude 5.x summarizers (`extract_haiku55_low`, `extract_haiku55_medium`) (#2857, #2858)

### ⚠️ Changed
- **`CDK_MANAGED_KB_NEW_DEFAULT` defaults to on:** new knowledge bases are created on Bedrock Managed KB, not legacy S3 Vectors. Existing KBs are untouched; migration and reconciler flags stay opt-in. Rollout switch, retires with the legacy pipeline (#2801, #2802)

### 🐛 Fixed
- **Project Files work on a deployment that never set `CDK_MANAGED_KB_NEW_DEFAULT`**; every file was refused, because a project accepts only a managed KB (#2802)
- **Answers render live after reasoning opened by an untyped `content_block_start`** (Kimi K3.1 and other `bedrock-responses` / `mantle` models showed only "Thinking" until a reload) (#2855, #2856)
- **Saved workflows, in development:** a new workflow's link is made from a real title, not "Untitled workflow" (#2861, #2864)
- **Coding-tool gateway** matches model ids across `us.` and `global.` inference profiles, so `global.openai.gpt-6.2-sol` is refused on `/v1/chat/completions`; setup snippets use Anthropic names for Claude (#2859)
- The Agent Share dialog no longer tells the owner of a Public, unlisted Agent that only people they share it with can find it (#2866, #2867)
- A failed upload's image or PDF preparation always marks the upload rejected, not pending (#2870)
- A failed voice cost calculation logs a warning instead of being dropped (#2798)
- Eval efficiency (`modelCalls`, `inputTokens`, `outputTokens`) counts only a turn's own model calls; `costUsd` keeps side calls (#2840, #2841)

### 🔒 Security
- CodeQL backlog: `tests.yml` drops its unused `ref` input (cache-poisoning / untrusted-checkout), seven log records scrub user-supplied values, plus 58 mechanical quality notes (#2798)
- Dependabot: `cross-spawn` 7.1.2, `glob` 14.0.6, `minimatch` 11.0.13, `css-what` 8.1.0 (dev-only paths) (#2860)

### 📦 Dependencies
- Infrastructure: `aws-cdk-lib` 2.278.0 → 2.279.0, `jest` 30.3.0 → 30.5.2 (#2860)
- Frontend: `css-what` 8.0.0 → 8.1.0 (dev-only) (#2860)

### 🔧 CI/CD
- A supply-chain test fails if `tests.yml` regains a `ref` input or a caller passes one (#2798)
- Tripwire test: Bedrock `inputTokens` must stay exclusive of cache buckets (strands-agents/harness-sdk#4618) (#2853, #2854)

### 📚 Docs
- Model data-handling notices spec (`docs/specs/model-data-handling-notices.md`) (#2083)
- Strands 1.69 follow-through: native-citations scoping note, #5699 is TypeScript-only, per-unlock decisions; Gate 1 dev probe passed (#2748, #2839, #2851, #2852)

## [1.43.0] - 2026-12-12

Quota requests and extensions turn on in our prod: users can ask for more quota, and admins grant, fund and report on extensions (`features.quotaRequests` in the production SPA build; `CDK_QUOTA_REQUESTS_ENABLED=true` is already set on the `production` environment). The skill import accepts a GitHub link to a `.zip` or `.skill` file. Compaction stops cutting every turn when the system prompt and tools alone fill most of the window (`AGENTCORE_MEMORY_COMPACTION_PREFIX_AWARE_ENABLED`, a new default-on Runtime rollout switch). `strands-agents` moves from 1.65.0 to 1.69.0. Saved workflows gain a locked request and a Workflows page laid out like Agents, in development. No new tables, GSIs, backfills, CDK resources or default changes.

### 🚀 Added
- **Quota requests and extensions on in our prod** (`features.quotaRequests: true` in `environment.production.ts`); still off by default for other deployments (#2833)
- **Saved workflows, in development:** "Starters can change the request" setting, written as `request_locked: true`, enforced on run create and approve (#2822, #2823)
- **Personal assistants, in development:** a brief reminds about an open loop that is overdue or due within two days (#2817)
- `POST /warmup/disk-noop` on inference-api, a measurement arm for the Runtime V2 warmup hook; CDK never configures it (#2837)

### ✨ Improved
- **Skill import from GitHub accepts a link to a `.zip` or `.skill` file**, read from the repository archive it already fetches, held to the upload cap, and refreshable from the stored source (#2834, #2835)
- **Saved workflows, in development:** the Workflows page uses the Agents page layout (grid/list, All / Mine / Shared with me) (#2821)
- `CLAUDE.MD` lists one line per feature flag; design prose moved to the specs and the docs-site rows (#2753, #2754)

### 🐛 Fixed
- **Compaction no longer cuts every turn under a large fixed prefix.** The ceiling rises to at least `prefix + 2 × floor`, so a cut that cannot bring the prompt under it is declined (#2829, #2830, `AGENTCORE_MEMORY_COMPACTION_PREFIX_AWARE_ENABLED`, default on, Runtime only)
- The Agent card's close button is hidden while a workflow run sheet is open in that conversation (#2824, #2831)
- `eval_harness.py baseline --family X --match Y` keeps the family's other cases (#2819, #2820)
- The smoke script's cost checks count only a turn's own `C#` rows, not side calls (#2825, #2826)

### 📦 Dependencies
- Backend: `strands-agents` and `strands-agents[bidi]` 1.65.0 → 1.69.0, with `text_only_input` accepting every media type so the catalog row decides (Ergo `.docx`), and our own GPT-6.2 system-prompt mover kept (#2748, #2749)

### 📚 Docs
- Runtime V2 warmup hook dev runs: the throwaway build is what warms sessions; the hook is on in dev (#2836, #2838)
- Weekly kaizen research, review prep and efficiency review for 2026-12-11 (#2812, #2813, #2818)

## [1.42.0] - 2026-12-11

A turn whose model keeps calling tools now stops at 200 tool rounds or 10 identical rounds. A Bedrock stream that fails before any text reaches the user is retried. Connecting a connector turns on its tools (`CONNECTOR_TOOL_AUTOENABLE_ENABLED`, a new default-on rollout switch). Role and grant changes reach every app-api server within about 5 seconds. Fewer avoidable prompt-cache re-writes: a document offload waits for the hard ceiling, OpenAI models use their own cache TTL, and GPT-6.2 reads PDFs as text and caches its system prompt. Standing threads, personal assistants, push notifications, the coding-tool gateway and more saved-workflow features land in development, all off by default. No new tables, GSIs, backfills or always-on resources, and no change to the AgentCore Runtime's environment.

### 🚀 Added

- **Tool-loop guard.** `ToolLoopGuardHook` ends a turn at 200 tool rounds or 10 rounds in a row that repeat the previous one exactly, with a recoverable `stream_error` `tool_loop_limit` and `toolLoopStop` on the last `C#` row (#2664)
- **Connecting a connector turns on its tools** when none are on. `complete-consent` returns `enabled_tool_ids`, and Customize › Connectors lists each connector's tools with a **Turn on** button (#2684, `CONNECTOR_TOOL_AUTOENABLE_ENABLED`, default on)
- **Run window for interval schedules:** `activeHours: {start, end}` in the schedule's time zone, on web and iOS (#2718)
- **Ergo 1.0** (`us.amazon.ergo-1.0`) in the curated model catalog (#2675)
- **Dropping files on a knowledge base uploads them** (#2747)
- **`aps-tui` detects newer releases and adds `/update`** (#2633)
- **Standing threads, in development** (`STANDING_THREADS_ENABLED` / `CDK_STANDING_THREADS_ENABLED` / `features.standingThreads`, default off, needs proactive runs):
  - data, posting and daily rotation (#2613, #2615)
  - thread turns (#2617)
  - watch runs read the thread, and the nightly notes sweep (#2619, #2624, #2735)
  - web and iOS clients (#2625, #2622)
  - task cards (#2631, #2637, #2635, #2654, #2660, #2662, #2732)
  - open loops (#2693, #2702, #2706, #2709, #2710, #2712, #2714, #2705)
  - `backend/scripts/thread_readout.py` (#2629)
- **Personal assistants, in development** (`PERSONAL_ASSISTANTS_ENABLED` / `CDK_PERSONAL_ASSISTANTS_ENABLED` / `features.personalAssistants`, default off, needs standing threads):
  - admin blueprints and their pickers (#2720, #2722, #2774, #2776)
  - starting blueprints, seeded by `backend/scripts/seed_personal_assistant_blueprints.py` (#2772)
  - the per-user copy (#2739)
  - memory, sources, schedules and loop sources (#2746, #2743, #2744, #2756, #2765, #2766)
  - web and iOS clients and onboarding (#2758, #2762, #2778)
- **Personal assistant evals:**
  - the eval world MCP server and simulator (`CDK_EVAL_WORLD_ENABLED`, test infrastructure, default off) (#2768, #2784)
  - simulated users (#2780, #2782)
  - the `personal_assistant` eval family and its Haiku 5.5 baseline (#2797, #2810)
  - `backend/scripts/pa_readout.py` (#2805)
- **Push notifications, in development** (`PUSH_NOTIFICATIONS_ENABLED` / `CDK_PUSH_NOTIFICATIONS_ENABLED` / `features.pushNotifications`, default off):
  - device registry and APNs sender (#2538, #2568)
  - iOS registration, lock-screen actions, an off switch and a service extension (#2543, #2550, #2552, #2565, #2605)
  - a daily push limit (#2598)
- **Notification preferences:** quiet hours and channels per urgency. On while proactive runs or push is on (#2555)
- **Coding-tool gateway, in development** (`API_KEY_GATEWAY_ENABLED` / `CDK_API_KEY_GATEWAY_ENABLED` / `features.apiKeyGateway`, default off):
  - `/v1/messages`, `/v1/messages/count_tokens` and `/v1/models` (#2590, #2592, #2593, #2600, #2602, #2638)
  - `/v1/chat/completions` (#2597, #2669, #2672)
  - `/v1/responses` (#2678)
  - the "Use with coding tools" tab (#2594, #2595, #2603, #2681)
  - docs (#2694)
- **Saved workflows, in development:**
  - Can use and Can edit sharing (#2648, #2656), and sharing carries the workflow's Agents (#2666)
  - Start from the Workflows page (#2799)
  - an optional `description:` (#2787, #2803)
  - a share link that opens the run sheet (#2789, #2811)
- **Proactive agents, in development:**
  - budgets, standing instructions, feedback and the action list in the web app (#2560, #2574)
  - a morning brief lists unopened findings (#2601)
  - a short-interval watcher caches its static prefix for 1h (#2609)
- **iOS companion app** (outside the deploy pipeline):
  - chat with streaming and markdown (#2572, #2577)
  - schedules and watchers (#2676)
  - connectors from the Today tab (#2683, #2685, #2699)
  - branding from `brand.config.ts` (#2680)
  - a collapsing, icon-only tab bar (#2642, #2716, #2730)
  - run results (#2612, #2679)
- Specs:
  - chief-of-staff thread (#2607)
  - personal assistants (#2688)
  - hold for brief and daily limit (#2581)
  - workflow script step (#2649)
  - the quiet-watcher triage T.2 readout (#2727)

### ✨ Improved

- A Bedrock stream that fails with a transient fault before any text or reasoning reaches the client is retried, and error codes match without case (#2668)
- GPT-6.2 models read PDFs as text and cache their system prompt as a developer message (#2627)
- Document offload waits for the hard ceiling while the prompt cache is live (offload reason `hard_ceiling`) (#2558)
- Head-of-turn compaction, offload and the restore-time anchor slide use the turn model's own cache TTL: 600 s or 1,800 s for OpenAI Responses (#2561, #2566)
- Memory loads on the turn path reuse the process's cached DynamoDB connection (#2752)
- The release readout subtracts compaction and document re-writes from unexplained waste. The `C#` row gains `compactionRewrite` / `documentRewrite` (#2545)
- Watch runs are told when they started and what now / today / fyi mean (#2588, #2589)
- The conversation cost meter counts workflow step costs live (`workflow_prompt_step.cost`) (#2788, #2806)
- The run sheet: in an Agent's new conversation, keeping its Agent, file first, a one-file workflow's file ticked, and an estimate priced as steps are billed (#2647, #2651, #2658, #2671, #2800)

### ⚠️ Changed

- `/chat/api-converse` and the gateway share one API-key guard, which refuses a user with no quota tier (#2591)
- Share export and fork pace their Memory writes at 4 a second, and a share export with a failed write now fails with 500 instead of creating a partial conversation (#2690)

### 🐛 Fixed

- A stopped turn stores its partial answer again (broken since 1.39.0) (#2579)
- Role and grant changes reach every app-api server within about 5 seconds, through an `RBAC_CHANGES` counter and a per-process watcher, instead of up to ~15 minutes (#2640)
- Pinned Agents show the published version to non-editors, not the draft (#2808)
- The KB reconciler anchors a cap-refused version on the ledger, not S3, and clamps at zero (#2725, #2740)
- The KB ingestion consumer keeps retrying its retrievability probe through a Bedrock `Retrieve` outage (#2728)
- Inbox payload counts return as numbers (#2557)
- Schedule page rows wrap on a phone (#2576)
- Quiet watcher runs stay out of the sidebar (#2737)
- Connector consent from a phone finishes through an https forward (#2691)
- iOS: a notification tap no longer crashes the app (#2550), Other sign-in options can choose another account (#2548), and the assistant's Ready screen shows (#2778)

### 🔒 Security

- Dependabot alerts (#2750):
  - the `dompurify` override is now ≥3.5.0
  - `lxml-html-clean` 0.4.7
  - `aws-cdk-lib` 2.278.0, for its bundled `minimatch`
  - `glob` 14.0.6 and `minimatch` 11.0.11 overrides
  - docs-site `i18next` 26.7.2
  - an `image-size` 2.0.3 override in the code sandbox's Office packages
- The push sender never logs an APNs device token (#2568)

### 🏗️ Infrastructure

- No new tables, GSIs or always-on resources, and no change to the AgentCore Runtime's environment
- **Only while their flags are on:**
  - push notifications add the projects table's stream, the push-sender Lambda and the `{prefix}-apns-signing-key` secret (#2538)
  - the eval world adds a table, a Lambda, a function URL and its simulator (#2768, #2784)
  - personal assistants add a worker grant on the assistants and agent-templates tables (#2739)
- **New environment variables:**
  - app-api: `STANDING_THREADS_ENABLED`, `API_KEY_GATEWAY_ENABLED`, `PERSONAL_ASSISTANTS_ENABLED`, `PUSH_NOTIFICATIONS_ENABLED`, `APNS_*` and `CONNECTOR_TOOL_AUTOENABLE_ENABLED`
  - the scheduled-runs worker: `STANDING_THREADS_ENABLED`, `HANDOFFS_ENABLED` and `PERSONAL_ASSISTANTS_ENABLED`
- The `agentcore-memory-throttles` alarm description says to check the operation first (#2690)

### 🔧 CI/CD

- The nightly keeps tests and the eval track. A new `weekly.yml` runs E2E against dev and scans the backend images. `nightly-deploy-pipeline.yml` is removed (#2643)
- Kiro worker pipeline files (`.kiro/agents/pipeline-*.json`, `AGENTS.md`, `schemas/finding.schema.json`, `scripts/gate.py`), merged into `main` directly and carried into this release (#2723, #2724)
- Weekly kaizen and efficiency reviews (#2498, #2517, #2696, #2697, #2701)

### 📦 Dependencies

- Backend: `h2` 4.4.1 added (APNs), `anthropic` 2.15.0 added (tests only), `lxml-html-clean` 0.4.5 → 0.4.7
- Frontend: `dompurify` override ≥3.4.16 → ≥3.5.0
- Infrastructure: `aws-cdk-lib` 2.274.0 → 2.278.0, `aws-cdk` 2.1146.1 → 2.1149.0, `glob` 14.0.4 → 14.0.6

## [1.41.0] - 2026-11-28

Structured extraction, field-set authoring and source provenance are now on by default (`=false` opts out), after two weeks in production. Organize lists and skill version history turn on in our prod and stay off by default. Also in this release: a PDF preview side panel, whole generated images with a lightbox, live thinking, a list of signed-in apps and terminals, and fixes that keep scheduled runs alive across sign-out. Proactive agents, prewarm prepare, the Runtime V2 warmup hook and native-app sign-in land in development, all off by default. `HEADLESS_ACTION_AUDIT_ENABLED` is a new default-on rollout switch. Manual steps: set two production variables, check the extraction model's catalog row, and run `backfill_schedule_budgets.py` only where proactive runs is on.

### 🚀 Added

- **PDF preview in the side panel** (pdf.js), with page links and quote highlights from citations and extraction values (#2402)
- **Generated images show whole in the conversation**, with a full-screen lightbox (#2400)
- **Signed-in apps and terminals** in Settings → Profile. A user can sign one out, and admins can with `DELETE /admin/users/{id}/devices`, audited as `user.devices_revoked` (#2529)
- **Sidebar conversation groups fold**, remembered per browser (#2406)
- **A personal schedule the platform stops tells its owner** with a `schedule_paused` notice (#2431)
- **Proactive agents, in development** (`PROACTIVE_RUNS_ENABLED` / `CDK_PROACTIVE_RUNS_ENABLED` / `features.proactiveRuns`, default off):
  - Quiet-watcher schedules that run headless and stay silent until something is new (#2433, #2442, #2446, #2449, #2451)
  - Answering a paused run from the inbox (#2460, #2469, #2471, #2475)
  - A daily budget per schedule, `maxCostPerDay` (#2523, `CDK_SCHEDULE_DEFAULT_MAX_COST_PER_DAY`, default `0.50`)
  - A grant-expiry warning (#2532)
- **Watch triage T.1/T.2, in development** (`WATCH_TRIAGE_ENABLED` / `CDK_WATCH_TRIAGE_ENABLED`, default off, needs proactive runs). It records a full watch run's probe and triages later runs in shadow with no model call. Adds `backend/scripts/watch_triage_readout.py` (#2463, #2483, #2510)
- **Unattended-run action audit** (`HEADLESS_ACTION_AUDIT_ENABLED`, Runtime only, **default on**, rollout switch, #1422). A scheduled run, Run now or inbox resume writes a `RUNACT#` row before any call not known to be read-only, and refuses the call if the write fails. `tool_result` gains an optional `audited` field (#2527)
- **Session prewarm prepare, in development** (`SESSION_PREWARM_PREPARE_ENABLED` / `CDK_SESSION_PREWARM_PREPARE_ENABLED` / `features.sessionPrewarmPrepare`, app-api only, default off). It builds the next send's agent while the user types. The A/B holdout is set by `SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT`, read by `backend/scripts/prepare_ab_readout.py` (#2480, #2485)
- **Runtime V2 build warmup hook, in development** (`CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED`, CDK only, default off). AgentCore calls `POST /warmup` while building each Runtime version (#2481)
- **Native-app sign-in.** `GET /auth/login?client=native` and `POST /auth/native/exchange` with PKCE, for 30-day sessions that never slide on idle. Off until `CDK_NATIVE_AUTH_REDIRECT_URIS` is set (#2421, #2410)
- **iOS companion app** (outside the deploy pipeline): sign-in, read-only conversations, and the inbox (#2415, #2522, #2525, #2529)
- **SPA halves of two existing in-development flags:** `features.agentVersionPinning`, which shows "Uses version N" on a workflow's Agent steps (#2327, #2328), and `features.mcpElicitation`, which renders a server's form in chat and adds a per-server toggle on the admin tool form (#2437, #2440). Both are off by default
- `backend/scripts/backfill_schedule_budgets.py` fills in `maxCostPerDay` on existing schedules where proactive runs is on (#2523)
- Specs and readouts: proactive gaps (#2429), quiet-watcher triage (#2453), answer from inbox (#2455, #2488), proactive trust (#2492, #2509, #2513), push notifications (#2536), skill retirement runbook (#2390), and the NSF CAREER saved-workflow example (#2477)

### ✨ Improved

- **Live thinking.** The reasoning block streams open while the model thinks, and a new `ClientFirstVisibleMs` metric sits beside `ClientFirstTokenMs` (#2497)
- Mobile and collapsed-sidebar header: one controls capsule and a full-width conversation header (#2398). Bigger sidebar nav icons (#2404). A greeting entry animation (#2396)
- PDF card thumbnails are sharp on Retina screens (#2467)
- Skill version reads reuse a warm connection (about 137 ms down to about 33 ms per read) (#2408)
- Workflow prompt and checklist steps read a real-size PDF, and later steps see the page each checklist value came from (#2462, #2465)
- A declined MCP form reads as declined everywhere, and the model is told what the user did (#2448)

### ⚠️ Changed

- **Now on by default; `=false` opts out:** `DOCUMENT_EXTRACT_ENABLED` / `features.documentExtract`, `FIELD_SET_AUTHORING_ENABLED` / `features.fieldSetAuthoring` and `SOURCE_PROVENANCE_ENABLED` / `features.sourceProvenance`. The Runtime gets these variables only while off. While extraction is on, it gets `DOCUMENT_EXTRACT_MODEL_ID` (#2540)
- `memory_save` asks for a description of about 100 characters and states the limit. This is one `toolConfig` rewrite at deploy (#2512, #2514)

### 🐛 Fixed

- **Signing out no longer stops every scheduled run.** Logout skips `RevokeToken` when the user's headless grant holds that token, the grant re-pins at web sign-in, and "Turn back on" recovers a refused grant (#2519, #2530, #2534)
- Interval schedules run their full cadence instead of pausing after 24 runs a day (#2495)
- The Schedules page says why a schedule stopped, and `paused_error` can be resumed (#2438)
- A resumed turn keeps every tool it was paused with: no "Unknown tool", no `toolConfig` rewrite (#2478)
- Two answers to one pause resume it once (#2489). A watch run answered in its conversation saves its report (#2493)
- The inbox pause check reads its caller's clock (#2503, #2506)
- The token retry works for header-presented sessions (#2410)

### 🔒 Security

- Terminal sign-in shows a code confirmation page before the login starts (RFC 8628 §3.3.1) (#2412)
- Logout ends the session on every app-api task within about 5 seconds through a `REVOKED` feed, instead of waiting for the 60-second cache TTL (#2425)
- `POST /auth/logout` revokes the Cognito refresh token for every client and ends header-presented sessions. The exception is a token held by a headless grant (#2421, #2519)
- `aps-tui logout` ends the session on the server (#2423, #2417)

### 🏗️ Infrastructure

- `ScheduledRunsWorkerInvoke` statement on app-api's existing invoke policy, synthesized only while proactive runs is on (#2469)
- Runtime `HooksConfiguration` override, only while the warmup hook is on and the Runtime is V2 (#2481)
- Turn-latency dashboard: a first-visible-output row and prepare-probe lines (#2497, #2480)
- No new tables, GSIs, Lambdas or alarms

### 🔧 CI/CD

- `deploy.sh` runs `check-runtime-warmup-hook-image.sh`. The image roll carries `hooksConfiguration` forward and exits 9 if it changed. `backend.yml` forwards `CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION` and the hook switch (#2481)

### 📦 Dependencies

- Frontend: `pdfjs-dist` 6.5.438 added (#2402)

## [1.40.0] - 2026-11-23

Skill scripts are trusted when a skill is adopted, not once per conversation. Binding someone else's scripts to an Agent or project asks the binder to review them once. Members see who reviewed them, and the tool rail names each script run. Admins get a switch that turns a skill's scripts off. With that in place, our prod turns on `run_code` and skill bundle import. Two new in-development features: skill version history with restore and an offer to update pinned uses, and organizing the Agents and Projects pages. Admins choose the model and effort for titles, tool summaries, compaction and extraction. Those side calls are now metered against the user's quota, and the harness's time before the first token has an alarm.

### 🚀 Added

- **Skill scripts are reviewed once, at adoption.** Saving an Agent or project that adds or moves a binding to a skill with scripts the binder didn't write by hand answers 409 `skill_scripts_unreviewed`. The new review sheet answers it, either with **Allow** (`scriptsReviewed: {skillId: hash}`) or with **Add without scripts** (`scriptsDeclined`). Every pinned scripted binding records a `SCRIPTS_REVIEW#AST#…` row, and the binder's own hand-written skill records an `authored` review with no sheet. Bindings that a save leaves alone are never asked about (#2371, #2385)
- **Members can see whose scripts run.** A badge on Agent details (the store listing too) and on project pages: "Runs scripts in a sandbox with no internet access · Reviewed by {reviewer}, {date}". The tool rail names a run, for example "Ran fill.py from pdf", with the trust line, author and version in the opened row. A new `GET /skills/scripts/trust` route serves the rail, and new `GET /agents/{id}/skill-scripts` and `GET /projects/{id}/skill-scripts` routes serve the badge. The import step says how many scripts a bundle includes, or how many a refresh changed (#2386, #2387)
- **Admin switch for a skill's scripts.** New delegable scope `admin.skill_scripts` and page `/admin/skills/scripts`. The page shows any skill's scripts, reviews and provenance. `PUT /admin/skill-scripts/{skillId}/switch` turns scripts off for every version or only the chosen hashes, audited as `skill.scripts_switched`. Authors get their own **Scripts can run** switch (#2384, #2386)
- **One trust verdict for skill scripts** (`apis/shared/skills/script_trust.py`). `run_code` enforces it on every call, reading the review and switch rows with one `BatchGetItem`. The Word tools run it in shadow: they write `verdict` and `wouldRefuse` to `skill.script_run` and never stop a script (#2354)
- `backend/scripts/script_trust_backfill.py` pins each existing Agent and project binding of a scripted user skill and writes its `backfill` review (#2379)
- **Skill version history, in development** (`SKILL_VERSION_HISTORY_ENABLED` / `CDK_SKILL_VERSION_HISTORY_ENABLED` / `features.skillVersionHistory`, app-api and the Runtime). Every content write to a skill is kept as a version, deduplicated by content. Owners and admins list, diff, download and restore versions in a **History** section, where a restore is a new version. **Where it's used** offers to update the Agents and projects still pinned to an older version (#2361, #2366, #2368, #2370, #2375, #2376)
- **Organize the Agents and Projects pages, in development** (`ORGANIZE_LISTS_ENABLED` / `CDK_ORGANIZE_LISTS_ENABLED` / `features.organizeLists`, app-api only). Members can hide items, sort by Recently added, Name or Custom, and **Arrange** both pages and Pinned by drag, arrow keys or Move up / Move down. **New** badges mark an item that arrived since the last arrange. Pinned agents reorder in place in the sidebar. The arrangement is stored as `ARRANGEMENT#agents` / `ARRANGEMENT#projects` items under `/users/me/arrangements/{surface}`. The pin order is written by `PUT /agents/pins/order` (#2363, #2369, #2372, #2373, #2377)
- **Admins import skill bundles into the skill catalog** from a public GitHub path or a `.zip`, preview the changes, and later check GitHub for changes. The routes are `/admin/skills/import/preview`, `/admin/skills/import` and `/admin/skills/{id}/import`, behind `admin.skills` and `SKILL_BUNDLE_IMPORT_ENABLED`. A new import is a draft with no role grants (#2344)
- **Task models.** Manage Models has a second tab where admins pick the catalog model, and effort where the model has it, for conversation titles, tool summaries, compaction and structured extraction. The setting is one `SYSTEM#TASK_MODELS` item in the managed-models table, read through the 60 s config cache (#2362, #2374)
- **A `turn-prelude-p50` alarm on harness time before the first token** (`PreludeTotalMs`, 6-hour p50). It fires above 1,500 ms on periods of 200 or more turns; tune it with `CDK_OBSERVABILITY_TURN_PRELUDE_P50_MS` / `CDK_OBSERVABILITY_TURN_PRELUDE_MIN_TURNS`. The release readout and the Releases tab show the prelude's stages by version (#2348)
- Specs: skill script trust at adoption (#2346), skill version history (#2353), and Agents and Projects page organization (#2358)

### ✨ Improved

- **Title, tool-summary and compaction side calls are metered.** Each model call writes a `C#` row (`callKind` `session_title`, `tool_summary`, `compaction_summary`), priced from the catalog row of the model that ran and counted against the user's quota and the conversation's cost. Rows are written off the event loop and never before the first token (#2381)
- **The release ledger's turn KPIs count chat calls only.** Workflow, brief, voice, api-converse and extraction calls get their own **Calls by kind** line in the readout and on the Releases tab (#2335)
- Agent Designer's skill **Update** control no longer needs `SKILL_VERSION_HISTORY_ENABLED` (#2385)
- The Workflows page keeps its list for the tab and shows skeleton rows on first load (#2360, #2365)
- Scrolled sidebar rows fade cleanly under **New Session**, and the selected conversation no longer has an orange left bar (#2392)

### 🐛 Fixed

- **Long "Run now" and scheduled runs no longer fail with "stream exceeded 300s budget"** while the agent is quiet. The harness waits 660 s of silence, the same as a chat turn, and a run is capped at 14 minutes so it ends before the worker Lambda's 15-minute timeout (#2350)
- **Titles work on any assigned task model.** Claude models had answered the opening message instead of titling it, and Haiku 5.5 spent its token ceiling reasoning. The Task models tab also shows catalog changes at once (#2374)
- Each `C#` row carries its own call's first-byte time, never the turn's last call's (#2337)
- Skill import no longer warns about a byte-order mark at the start of a file (#2356)
- A skill script that starts and exits non-zero reads "Ran {file} from {skill}, which failed", not "Didn't run". The review sheet's View links are readable in dark mode (#2389)
- The eval case `skill_reactivated_after_compaction` requires a reload only after a compaction cut retired the skill (#2342)

### 🏗️ Infrastructure

- One new CloudWatch alarm, `turn-prelude-p50` (#2348)
- New variables forwarded in `platform.yml`: `CDK_ORGANIZE_LISTS_ENABLED`, `CDK_SKILL_VERSION_HISTORY_ENABLED`, `CDK_OBSERVABILITY_TURN_PRELUDE_P50_MS`, `CDK_OBSERVABILITY_TURN_PRELUDE_MIN_TURNS`
- Our prod turns on two existing in-development flags, skill bundle import and the code sandbox (`run_code`), and `environment.production.ts` sets `features.skillBundleImport`. Both stay off by default. The code sandbox adds its Route 53 Resolver DNS Firewall (4 resources) in our prod (#1798)

### 🔧 CI/CD

- **CI fails when the turn path adds a round trip before the first token.** `tests/apis/inference_api/test_turn_path_io_inventory.py` runs four turns through the real handler against a production-sized world and holds them to a committed inventory (turn-path spec §6F, invariant I11) (#2339)

### 📚 Docs

- Skill version history spec updated with what shipped (#2380)

## [1.39.0] - 2026-11-22

Workflow runs and the workflow designer, all in development and off by default. A message can hand work to several Agents from one approval sheet, and their results come back as one card. A run's shape can be saved, designed on a canvas with stages, tested, and started again, with prompt steps, checklist steps and pinned Agent versions. Skills can run their own scripts with `run_code`, which is also in development: Python or Node, in a new isolated Code Interpreter that has no network path out, with an optional read-only LibreOffice mount. Every existing Code Interpreter tool now runs in that interpreter. Long-context pricing is metered. `knowledge_files` works for users of a PUBLIC Agent. Generated files get a new output card.

### 🚀 Added

- **Workflow runs, in development** (`WORKFLOW_RUNS_ENABLED` / `CDK_WORKFLOW_RUNS_ENABLED` / `features.workflowRuns`, app-api only, needs handoffs). Mentioning up to 8 Agents opens one review sheet with one card, one brief, the files and an input-cost estimate. Start approves the run once, and up to 4 steps then run at a time as background handoffs. The source thread shows one row for the run, with **Stop run** and **Bring back results**, and the results come back as one card with a part per step. A run's step conversations nest under the source conversation in the sidebar (#2189, #2195, #2193, #2194, #2199, #2208)
- **Saved workflows and the designer, in development** (`WORKFLOWS_ENABLED` / `CDK_WORKFLOWS_ENABLED` / `features.workflows`, app-api only). A workflow is stored as `references/workflow.<name>.md` in a skill and is listed, created, read, written and deleted under `/workflows`. The **Workflows** page and the designer show a canvas that lays itself out, plus a Step tab and a Preview tab, which is the real approval sheet. **Save as workflow** is on a finished run's row. A workflow can be started from the composer's `+` menu or in a new conversation. The designer also has stages (a step's **Reads**), a Result that merges and starts by itself, a test run you watch on the canvas, and runs drawn as graphs (#2221, #2223, #2225, #2228, #2233, #2236, #2249, #2251)
- **Prompt steps, in development** (`PROMPT_STEPS_ENABLED` / `CDK_PROMPT_STEPS_ENABLED` / `features.promptSteps`, app-api and the Runtime). A workflow step can be one model call over the run's files, with no Agent and no conversation. It runs on a new `workflow_prompt` invocation, so a run's steps share one cached copy of the documents (#2272, #2273, #2279, #2284)
- **Checklist steps, in development** (`CHECKLIST_STEPS_ENABLED` / `CDK_CHECKLIST_STEPS_ENABLED` / `features.checklistSteps`, app-api and the Runtime). A workflow step can run the workflow skill's own field sets over the run's files, one cached call per set, with typed values, quotes and `source_provenance` states. List fields are supported, and a run with a checklist step can be saved as a workflow, which copies its field sets (#2293, #2295, #2310, #2308, #2322)
- **Agent version pinning for workflow steps, in development, backend half** (`AGENT_VERSION_PINNING_ENABLED` / `CDK_AGENT_VERSION_PINNING_ENABLED`, app-api, and the Runtime only while the whole chain is on). An Agent step that records `@ <n>` is judged by one rule. The sheet shows each pinned step's state and offers "Use version P", and run create records the version. The Runtime and SPA halves follow (#2324)
- **Suggested handoffs, in development** (`HANDOFF_SUGGESTIONS_ENABLED` / `CDK_HANDOFF_SUGGESTIONS_ENABLED`, Runtime only, needs handoffs; `suggest_handoff` catalog row seeded `enabledByDefault: false`). The model can offer a chip that opens a separate conversation, without stopping its turn. **Start** opens the handoff review sheet. New SSE event `handoff_suggested` (#2177, #2180)
- **`run_code`, in development** (`CODE_SANDBOX_ENABLED` / `CDK_CODE_SANDBOX_ENABLED`, Runtime only; `run_code` catalog row seeded `enabledByDefault: false`). It runs a bound skill's `scripts/*.py`, `.js`, `.cjs` or `.mjs`, or Python or JavaScript the model writes, in the isolated interpreter, on the conversation's files. Each run is its own process, with output files returned as download cards. Scripts run only from the user's own skills or admin-catalog skills (#2254, #2263, #2312)
- **LibreOffice for `run_code`, in development** (`CODE_SANDBOX_OFFICE_ENABLED` / `CDK_CODE_SANDBOX_OFFICE_ENABLED`, Runtime only, needs the code sandbox). A read-only EFS mount at `/mnt/office` sits behind a Route 53 Resolver DNS Firewall that answers only the file system's name. `seed_code_sandbox_office.py` installs a pinned, checksummed build. The mount also carries docx-js and the pptx skill's Node packages, icon recipe included (#2285, #2304, #2323)
- **Long-context pricing is metered.** A catalog row can declare `longContextThresholdTokens` and multipliers, and `CostCalculator.rates_for_call` applies them. The curated Claude Haiku 5.5 row bills 5× above 100K tokens, and the curated OpenAI rows bill 2×/1.5× above 272K. `C#` rows carry `longContext: true`, and the context meter names the threshold (#2235)
- `CDK_AGENTCORE_RUNTIME_GENERATION`, an optional GitHub environment variable. Changing it recreates the AgentCore Runtime under a new name, starting again at zero versions, for a Runtime at its 1,000-version quota (#2240)
- Specs: workflow runs (#2187), the workflow designer (#2201, #2219, #2267, #2287, #2321), the skill code sandbox (#2253), the agent plan tool (#2271), and the agentskills.io conformance spec (#2185)

### ✨ Improved

- **Generated files get an output card.** The tool call that made a file folds into the tool rail, and the file shows under the rail as one card with a preview of its opening lines or first rows. The same short output card is used for artifacts and browsed pages (#2207). Preview is compact and sits after Download (#2259)
- **Memory tools read plainly in the tool rail**: "Saved a memory", "Updated the memory index" and so on, plus a "saved a memory" readout in the rail header (#2183)
- **Web crawls ingest linked PDFs.** A crawl no longer fails them as an unsupported content type, and it skips other file types quietly (#2119)
- **Skill import keeps whole Office skills.** `.xsd` and `.xml` files are stored and served as inert `text/plain`. A skill may hold 64 files (was 50), and a file may sit 5 folders deep (was 4). Filenames may start with `_`, so `__init__.py` keeps its name (#2282, #2303, #2275)
- Each workflow run step's conversation title names its Agent ("Budget reader · Proposal review"), and the top nav shows the name only once (#2214, #2216)
- AgentCore Runtime updates that change nothing no longer cut a new Runtime version: `platform.yml` stops re-sending the live image (#2240)

### 🐛 Fixed

- **`knowledge_files` no longer refuses the users of a PUBLIC Agent** ("You don't have access to this assistant's Knowledge"). It now resolves access through the same check that admitted the turn (#2300)
- **Source verification no longer flags a correct number that the document spells out** ("Two domestic conferences" for `2`), under a new `number_word` method (#2298)
- **Structured extraction keeps its schema enforced on models that refuse forced tool choice** (Sonnet 5.5, Opus 5.5), instead of failing with `SchemaTooComplexError` (#2291)
- **A web-crawl knowledge base's first scheduled re-crawl re-indexes only changed pages**, not the whole site. The first crawl now stores `contentHash` (#2262)
- **Send to *{title}* works on an answer streamed in this tab without a reload.** Live message ids drifted one behind the server after each tool round, and feedback, rewind and fork used the wrong message too (#2212)
- **The chat's file preview shows decks the pptx skill builds.** It had said "This file couldn't be read as a PowerPoint presentation" for any pptxgenjs deck of two or more slides, which list slide masters the file doesn't contain. Their dark layout backgrounds now preview dark instead of white. The preview repairs its own copy of the file; the download is unchanged (#2331, #2333)
- The sidebar's focus rings meet 3:1 in dark mode, the user menu's ring is visible on the light sidebar, and the first nav entry's ring is no longer clipped (#2210)
- Workflow-run fixes from dev checks: a queued step no longer starts while the page unloads (#2203). Steps stay current after a reload (#2242), and a waiting step's approval card shows in the designer's test run after a reload (#2238). The sidebar reads only runs that are still going (#2247). A run row and its first send work in a conversation with no turns (#2234), and a starting Runtime session is polled every 0.5 s (#2243). The merge starts while the run's own file is still on the composer (#2256), Start takes the run's files off the composer, and the sheet stays on screen on phones (#2260). **Stop run** stops Agent steps in every tab (#2307). Prompt-step cost rows no longer read as avoidable cache misses, and answers are no longer cut off (#2277). Stopped prompt and checklist parts are named as steps, and prompt answers render as Markdown (#2289). Two cleanups (#2315)

### 🔒 Security

- **Every Code Interpreter tool now runs in one interpreter with no network path out.** That covers Word, Excel and PowerPoint generation, `generate_diagram_and_validate`, `analyze_spreadsheet` and Word skill scripts. The interpreter is `VPC`-mode in an isolated VPC: no gateway, NAT, endpoint or route, a security group with no egress, and DNS off. It replaces the `PUBLIC` and `SANDBOX` interpreters (#2245)
- Generated documents now count against the user's file storage quota for every caller of `_store_document` (#2254)

### 🏗️ Infrastructure

- Isolated sandbox VPC (2 subnets, 2 route tables, a security group with no egress, `DeletionPolicy: Retain` on network resources) and one `VPC`-mode Code Interpreter, replacing the two old interpreters, net +8 resources, one more VPC (#2245)
- While `CODE_SANDBOX_ENABLED` is on: a Route 53 Resolver DNS Firewall on the sandbox VPC (4 resources). While `CODE_SANDBOX_OFFICE_ENABLED` is also on: an EFS file system, its read-only access point and a seeding interpreter on its own role (about 14 resources) (#2285)
- `ContainerUri` is no longer an SSM-resolved template parameter, and `CDK_AGENTCORE_RUNTIME_GENERATION` is forwarded in `platform.yml` (#2240)
- New `CDK_*_ENABLED` variables forwarded in `platform.yml`: `HANDOFF_SUGGESTIONS`, `WORKFLOW_RUNS`, `WORKFLOWS`, `PROMPT_STEPS`, `CHECKLIST_STEPS`, `AGENT_VERSION_PINNING`, `CODE_SANDBOX`, `CODE_SANDBOX_OFFICE`
- Our prod turns on three existing in-development flags: the release ledger, concurrent tool execution and project file readiness. `environment.production.ts` sets `features.releaseLedger` and `features.projectFileReadiness`. All three stay off by default (#1798)
- Shipped defaults: 437/500 resources. With every opt-in flag on: 466/500 (#2326)

### 📚 Docs

- Kaizen research and review prep for 2026-11-20, and the 2026-11-20 efficiency review (#2198, #2297, #2196)
- Workflow runs step 1 and step 2 outcomes recorded in their specs (#2217, #2265)
- Benchmarks republished from this release's runs: Claude Haiku 5.5, Sonnet 5.5 (replacing Sonnet 5) and Opus 5.5, 146 cases at k=3, in `docs-site/src/data/benchmarks.json` and the README table

## [1.38.0] - 2026-11-19

Skills follow the agentskills.io format end to end. A skill can be downloaded as a bundle, and imported from one (a `.zip` or a public GitHub path, in development). Skill files keep their folders. Word skill scripts run in a dedicated sandbox without network access and with a time limit. Skill changes are audited, and an edit that reaches other people's agents asks first. Knowledge-base citations name the document and link to the web page they came from, and can show the indexed text. MCP Apps that render from structured results draw their content and follow dark mode, Run now runs in the background, and the terminal client gains pipe mode.

### 🚀 Added

- **Download a skill as an agentskills.io bundle.** The owner gets **Download skill** on the skill's page (`GET /skills/mine/{id}/export`), and an admin gets it on a catalog skill (`GET /admin/skills/{id}/export`). The bundle is `{slug}.zip` with `SKILL.md`, `references/`, `scripts/` and `assets/`, and an unchanged skill exports to identical bytes. Optional `?version=n` (#2155)
- **Import a whole skill bundle from a `.zip` or a public GitHub path, in development** (`SKILL_BUNDLE_IMPORT_ENABLED` / `CDK_SKILL_BUNDLE_IMPORT_ENABLED` / `features.skillBundleImport`, app-api only, off by default). A preview lists what the import adds, updates, deletes and skips. A re-import refreshes the live skill and never cuts a version, so a pinned project keeps its version (#2127)
- **Skill files keep their folders.** A bundle's `references/legal/nda.md` stays at that path through import, export, `read_skill_file`, the REST file routes and the SPA file lists. A bare filename still works when only one file has it. Existing rows read exactly as before, with no migration (#2163)
- **`my_skill_write_file` can write a skill file from an attachment** (`from_attachment`). A `.md` or `.txt` file is copied byte for byte, and a `.docx` is converted to Markdown, so a long document is no longer retyped by the model. The approval card shows the source, the SHA-256 of what will be written and a diff against the current file (#2128)
- **Skill changes are audited.** Every create, update, import, refresh, delete, export and Word skill-script run writes one audit record, with ids and hashes only, and a no-op save records nothing. The Runtime writes the `my_skill_*` and script-run records (#2162)
- **An edit that reaches other people asks first.** Saving or re-importing a skill that is bound, unpinned, to a shared Agent or a project returns `409 skill_reach_unconfirmed` with who it reaches; the SPA asks and resubmits with `confirmReach` (#2162)
- **Imported skills are pinned when bound to an Agent**, and pickers show "Pinned to v*n*". Skill pages, pickers and the share dialog show where an imported skill came from (#2162)
- **Knowledge-base citations link to the crawled web page** they came from, with an **Open page** link (#2130, #2132)
- **View content** on a knowledge-base citation opens the text the knowledge base indexed for a web page or a markdown or plain-text document (`GET /assistants/{id}/documents/{documentId}/content`, read-only, bounded to 1 MB, only when the Agent shows citations and allows downloads) (#2142)
- **The model is told when a tool result is on screen as an MCP App**, so it does not repeat the App's contents. One constant sentence is appended to successful App results (about 50 input tokens), only while the host can frame Apps (#2179)
- **Voice mode interrupt level**: a slider with a live mic meter in the voice overlay, stored per browser (#2169)
- **Terminal client pipe mode** (`aps-tui -p`): one turn, answer to stdout, progress to stderr, stdin appended to the prompt; a paused turn exits 3 (#2145)
- Design spec for a coding-tool gateway for API keys, docs only (#2170)

### ✨ Improved

- **Word skill scripts run in a dedicated sandbox without network access and with a 120-second time limit.** A second Code Interpreter (`networkMode: SANDBOX`) runs skill scripts only; model-written `python_code` keeps the existing interpreter. Its id is read from `/<prefix>/agentcore/skill-script-interpreter-id` inside the tool call (#2149)
- **One bounded `SKILL.md` parser on every read and write path**, with size, node and depth limits, no YAML anchors or aliases, and a 200 KiB instructions cap. Skill names and descriptions refuse invisible and control characters. Admin create refuses an id that would activate under another skill's name (#2147)
- **The projected `SKILL.md` passes agentskills.io validation in strict mode.** Admin create and update accept and return `allowedTools` and `skillMetadata`. A skill that declares `compatibility` shows it when activated. `backfill_skill_bundles.py --projections-only` regenerates stored projections (#2151)
- **A skill whose stored metadata holds non-string values can be edited again.** Such values, and a non-string `license`, are warnings on input rather than errors (#2153)
- **One ingest path for `SKILL.md`.** Both **Import SKILL.md** buttons use the server parser and list its errors and warnings. The admin form keeps `allowed-tools` and metadata. A `description: Use when: …` slip imports with a warning. Bundle import takes the skill's id from its frontmatter `name`, and a refresh preview shows a diff (#2157)
- **Compaction names the skills it retires.** When a cut removes the turn that activated a skill, the summary says which skills were active and to activate them again. The activation result's file listing is now **Bundled files**, grouped as References, Scripts and Assets (#2159)
- **Knowledge-base citations show the document's own name**, not the indexed file name (#2134), and their excerpts read as plain text instead of raw markdown (#2141)
- **The clarifying-question picker takes up to 8 options** per question, up from 4 (#2144)
- The Skill Creator's guidance tells the model to write an attached document by reference (#2128)
- **Deleting a skill that a project or shared Agent uses asks first** (`DELETE /skills/mine/{id}` → `409 skill_reach_unconfirmed`, then `?confirmReach=true`; pinned bindings count). The import preview reports repaired problems as warnings, and the 50-file cap, branch-name and "No SKILL.md" messages are clearer (#2168)

### 🐛 Fixed

- **Atlassian MCP App widgets render** instead of an empty white frame: the App receives `structuredContent` and `_meta` with the tool result (live, on reload, and on App-initiated calls), and the sandbox proxy sets the App's `dark` class in a dark-mode host (#2175)
- **Run now no longer times out on long scheduled runs**: `POST /runs/now` returns `202` and runs in the background, and the SPA polls the new `GET /runs/{runId}` (#2171)
- **Voice mode no longer answers its own voice** through speakers: the mic sends silence while the agent is audible, and speaking above the interrupt level opens it with a pre-roll (#2169)
- **A pinned project's Skills page names the commit it runs**, not the latest re-import's; versions record their import source (#2168)
- **The reach check also names projects the author added the skill to as an editor.** A skill its author bound, unpinned, into someone else's Shared Project now appears in the approval card and the `409 skill_reach_unconfirmed` summary; a pinned binding there is listed as pinned. Keyed reads only, on skill writes (#2165)
- **An MCP App form no longer sits in a white frame in dark mode**, and a submitted form shows its result after a reload instead of an empty form marked "Waiting for you" (#2138)

### 🔒 Security

- Dependabot alerts patched: `soupsieve` 2.9 → 4.1.1, `opentelemetry-api` 1.45.1 → 1.45.2, docs-site `astro` 7.3.3 → 7.4.12 (#2125)

### 🏗️ Infrastructure

- New Code Interpreter for skill scripts (`CfnCodeInterpreterCustom`, `networkMode: SANDBOX`) and its SSM parameter, with Runtime grants on that interpreter and parameter only (#2149)
- Runtime role gains `dynamodb:PutItem` on the audit-log table only; `DYNAMODB_AUDIT_LOG_TABLE_NAME` joins `derived_environment.json` (#2162)
- `CDK_SKILL_BUNDLE_IMPORT_ENABLED` forwarded in `platform.yml` (#2127)
- The MCP App sandbox proxy frames Apps transparently (`proxy.js`, ships with the platform deploy) (#2138)

### 📦 Dependencies

- Backend `requires-python` is now `>=3.12` (every runtime image is 3.12 or 3.13), for `soupsieve` 4.x (#2125)

### 🔧 CI/CD

- The delete-burst event-loop test keeps garbage-collector pauses out of its lag probe (#2131)
- The eval set benchmarks Sonnet 5.5 instead of Sonnet 5 (#2136)

## [1.37.0] - 2026-11-17

Voice mode runs in Shared Projects. An Agent's knowledge base can import a whole Drive folder and keep it in sync, and the agent composer's settings become folding cards. Word and PowerPoint charts reach the model as their plotted numbers. The SPA moves to Angular 22 with an OnPush chat shell and `FetchBackend`, and `strands-agents` moves to 1.65.0. Stop now reaches an in-flight tool call. A web crawl stays in its section of the site, keeps one document per page, and no longer requests a non-public address. Images stay reachable after compaction. Under the token profile, a turn's attachments are held to the request budget instead of 7 MB. A bulk document delete no longer blocks app-api's event loop; that is the 2026-11-16 prod alarm. Conversation rewind and fork are now on by default, and a rewind says that memories already saved from those messages stay. New flag: `CONCURRENT_TOOL_EXECUTION_ENABLED` (in development, default off). Retired: four default-on rollout switches. No GSI changes, no backfills; one optional re-seed for the Skill Creator's new reference file.

### 🚀 Added

- **Voice mode in Shared Projects.** A project's harness runs in voice the way a typed project turn does: the project's instructions, project memory and its tools, the shared-conversation tools and `project_files`. Voice sessions save `projectId`, so they appear in the project's conversation list and its cost rollup. A new owner-only `voiceEnabled` project setting (on by default, audited) is set through `PATCH /projects/{id}`. Voice is also off while a bound tool isn't `voiceAvailable` or the project's files are too large to send to voice whole. `GET /projects/{id}/voice` returns the status, and the project rail shows a Voice row. Plain voice now applies the conversation mode saved on the session (#2115)
- **Import a Drive folder into an Agent's knowledge base, and keep it in sync.** `POST /assistants/{id}/documents/import-folder` walks the folder and its subfolders under the folder-attachment caps and skips files the knowledge base already holds, so a re-import picks up only new files. The Drive picker offers **Import this folder** for Agents, and with `features.folderSync` a **Keep in sync with the folder** box. That creates a weekly `drive_folder` policy, which the knowledge-base card lists and manages (interval, Sync now, pause, Reconnect, stop) (#2114, #2116)
- **Word and PowerPoint charts reach the model as data.** `apis/shared/files/office_charts.py` reads the series, categories and values Office caches in each chart part. It renders them as a `[chart: …]` line with a markdown table, or as one line inside a table cell or the paragraph index. Before, Word wrote `[image: Chart 1]` and `read_powerpoint_presentation` wrote nothing. PowerPoint group shapes are now walked for text, and pictures are named by their alt text (#2069)
- **Concurrent tool execution, in development** (`CONCURRENT_TOOL_EXECUTION_ENABLED` / `CDK_CONCURRENT_TOOL_EXECUTION_ENABLED`, AgentCore Runtime only, off by default). A model's tool batch runs on Strands' `ConcurrentToolExecutor`. `ToolConcurrencyPlugin` lets only calls known to be read-only overlap and serializes every other call behind one lock per agent. Results reach history in the order the model asked for them, so the prompt and cached prefix are unchanged (#2093)
- **Kimi K3.1 Pro – Highspeed** (`us.moonshotai.kimi-k3.1`) curated on the `bedrock-responses` transport at the model card's rates ($4.40 / $22.00, cache read $0.22) (#2098)
- **A Word skill script can read and write the `.docx` itself** (`WORD_SKILL_SCRIPTS_ENABLED`, in development). A script that defines `run_file(input_path, output_path, params)` gets the file paths, and nothing re-saves the package around it. `params` travels as a file, and its limit rises from 16 KB to 64 KB (#2101)
- **The project page uses the conversation composer**, so starting a project task gets attachments, Drive and folders, `/` skills, dictation, the model picker and the readiness strip. `/` offers the project's skills, not the user's own (#2094)
- **A project's Skills page shows what is selected, and members can read a bound skill.** A summary with a chip per selected skill, marked rows, and a read-only viewer with the instructions and bundle files. The skill's author also gets **Edit skill** (#2103)
- **The Skill Creator can add a structured extraction to a skill it writes.** A new reference file, `structured-extraction.md`, tells the model when a field set is worth offering, how to write one (format, the 14-field ceiling, `find` phrases), and what the skill's instructions must say so `document_extract` runs it. `my_skill_write_file`'s result for a `field-set.<name>.md` file now lists the fields it stored, says when structured extraction is off in the deployment, and flags a field set saved under the wrong kind. `my_skill_read` marks field-set files, and deleting one says to update the instructions. The seven `my_skill_*` specs are unchanged (pinned by digest), so the cached prefix is not rewritten. A deployment that already seeded `skill_creator` gets the guidance only after an admin adds the file and the two `SKILL.md` edits (`docs/specs/skill-creator.md`, Field sets) (#2073)

### ✨ Improved

- **The agent composer's settings are folding cards.** Persona, Model, Tools, Skills, Knowledge base, Starters & discovery and Voice mode each get one header with a one-line summary. Optional cards start folded, and a warning that needs action stays outside the fold. Skills use the shared searchable selector, grouped My skills / Shared with me / Organization. The knowledge-base list scrolls in the card and gains search and source filters at six or more documents. Each row has one **Open** action, and the rest moves to a row menu (#2114)
- **Artifact cards in a conversation use the shared content card**, with a live miniature, a type chip, **Open**, and a menu for Share, Download, Rename and Delete. Clicking the card body no longer opens it. Each card mints one render token the first time it nears the viewport (#2074)
- **A skill's reference file stays inline up to 16,000 tokens**, instead of being offloaded at 4,000 and fetched straight back. `AGENTCORE_SKILL_FILE_INLINE_MAX_TOKENS=0` restores the old gate (#2102)
- **`analyze_spreadsheet` names a workbook's other sheets in its rejection**, and links each sheet's own capitalisation to its lowercase CSV, so a model stops spending rounds looking for the second sheet (#2076)
- **`verify_sources` asks for the bare value, one document per call.** Its spec now says `value` is only the value as the passage prints it, and that claims from different documents go in separate calls. A value that is really a description gets its own method and one hint. The spec change rewrites the cached prefix once per deployment where the tool is on (#2072)

### ⚡ Performance

- **The chat shell's five components are OnPush** (`App`, `Sidenav`, the session page, `ChatInputComponent`, `MessageListComponent`), so a streaming reply no longer re-checks the composer and the message list on every pass (#2044)

### ⚠️ Changed

- **Conversation rewind is now on by default; `SESSION_REWIND_ENABLED=false` / `CDK_SESSION_REWIND_ENABLED=false` opts out** (SPA: `features.sessionRewind`). It ran in production from 1.32.0 with the switch never flipped. It is a feature switch, so the opt-out stays. The AgentCore Runtime copy is now written only while off, so the default spends none of the V2 environment budget. A rewind now ends with a notice that anything already saved to the user's memories from those messages stays there, with a link to Memories, because long-term memory extracts a turn about a minute after it and a rewind cannot undo that (`docs/specs/conversation-rewind-and-fork.md` §7.3) (#2121)
- **Conversation fork is now on by default; `SESSION_FORK_ENABLED=false` / `CDK_SESSION_FORK_ENABLED=false` opts out** (SPA: `features.sessionFork`). It ran in production from 1.32.0 with the switch never flipped. It is a feature switch, and its Runtime copy is now written only while off (#2121)
- **`HttpClient` runs on Angular 22's `FetchBackend`.** The global error toast reads the same as before for a request that got no response, and its details say `Network error: Failed to fetch` (#2047)
- **A web crawl started at a home page no longer follows links into subdomains** (`example.com/` → `docs.example.com`); see Fixed (#2108)

### 🐛 Fixed

- **A bulk document delete no longer takes app-api down.** On 2026-11-16, 658 single-document deletes in four minutes blocked the event loop for up to 8.5 s, and ECS replaced all three tasks on failed health checks. The delete path's DynamoDB calls now run in worker threads (`apis/shared/blocking_io.py`; inline on the Runtime, so TTFT is unchanged). The orphaned-crawl cascade is coalesced per assistant, and background cleanups are capped at 8 per task (#2104)
- **Stop reaches an in-flight tool call.** `_mark_session_cancelled` called `agent.cancel()` on our wrapper, which has none, so a Stop during a slow MCP call let it run to the end. Each turn now passes its own `cancel_signal` to Strands' `stream_async`, and the write to Strands' private `_cancel_signal` is gone (#2091)
- **Sonnet 5 no longer hits the model read timeout on a long think.** It thought with display `"omitted"`, which sends no bytes while it reasons: a prod turn sat silent for 603 s. It now gets `display: "summarized"`, which is not part of the cache key (#2085)
- **A resend just after Stop shows "Already responding", not "Chat Request Failed".** app-api now maps the Runtime's 424 by the status its body names, instead of by whether the lease was still held (#2092)
- **A null interrupt response is refused before the lease** as `invalid_interrupt_response`, and the pause is kept, ahead of Strands 1.65 raising on one (#2082)
- **Composer attachments stay with their conversation and message.** A starter prompt sends through the composer, so files from an earlier chat no longer show up in the next new one. Each Agent and project gets its own new-conversation draft. The five-file limit counts uploads still queued. The "over 7 MB" notice is gone, because that path still attaches the file (#2105)
- **Leaving an Agent or project conversation puts back the user's own model**, instead of keeping the Agent's selected for the next plain chat (#2094)
- **Kimi K3.1 no longer takes K3's explicit-caching path**, which a substring match sent it down at about 40% more input cost. The match is now on the bare id or the id after a profile prefix (#2098)
- **A connector's pasted client ID and secret are trimmed before saving**, in the SPA and in `OAuthProviderCreate` / `OAuthProviderUpdate`. A stray newline in a GitHub secret failed consent silently after the user authorized (#2117)
- **Links in dark mode meet AA contrast**: 6.44:1 on the assistant bubble, up from 2.14:1. The color keeps the brand's hue (#2118)
- **The knowledge base no longer shows a Managed/Classic badge.** The chip beside Uploaded Documents named which retrieval engine served the knowledge base. Managed is now the default for every new knowledge base, so the label told authors nothing they act on, and it said "Classic" while the engine status was still loading, so a managed knowledge base flashed "Classic" on every page load. The engine still picks the document status wording, and the upgrade card for knowledge bases still on the classic engine is unchanged. (#2110)
- **A turn's attachments are no longer held to 7 MB under the token profile.** The planner's `token` profile, on in prod since 1.36.0, still applied the legacy 7 MB combined budget, which existed to keep the persisted user message under AgentCore Memory's 10 MB event quota. Handles keep documents and stored images out of that message now (§6.2). So the budget is now the request's 16 MB raw, less the native bytes a warm agent's history will send again, which the route counts with a `len` walk over the live agent's messages on turns that attach something. That count also stops two large warm turns from passing Bedrock's 32 MB payload ("Input is too long"). On 2026-10-30, five image-heavy PDFs (16.5 MB) left a 4.04 MB one on demand, and the model never read it. Every PDF under the 4 MiB per-file limit now goes native. The 7 MB still holds images posted as base64 `files` with no upload row, whose bytes stay in Memory. `GET /files/limits` serves `inlineBudgetBytes: 16777216` under the token profile, so the composer's notice follows. `attachmentPlan` on the `C#` row gains `heldNativeBytes` when non-zero. If naming a message's uploads fails, its documents are still persisted as handles, never as bytes. The `legacy` profile is unchanged (`docs/specs/unified-attachment-delivery.md` §4.4.1) (#2106)
- **A web crawl keeps one document per page, however many URLs reach it.** Most sites redirect between `example.com` and `www.example.com`, and from `/x` to `/x/`, while linking to both forms. The crawler deduplicated on the URL a link named, so on dev a crawl of `boisestate.edu/research` stored the research home page and a highlights page twice each, spending 2 of its 25 pages on copies. A page is now recorded under the URL it lands on after redirects (the start URL keeps its own record). A second URL that lands on a page already fetched is skipped, and its page-budget slot is given back. Links are resolved against the URL the page landed on. A redirect that leaves the crawl's section, or lands on a non-public address, is no longer ingested; a start URL that does the latter fails. On a KB sync, a page stored twice by an earlier crawl is seen only under its landing URL, so the miss counter retires the other copy after two runs. (#2109)
- **A web crawl stays in the section of the site it starts from.** A crawl started at `boisestate.edu/research/` followed any link on the domain, so the site navigation pulled in the home page and other sections, and they filled the page budget before the research pages did. The crawler now follows only links at or under the start URL's path (`/research` and `/research/` both mean `/research/`; a page like `/research/index.html` means its folder; a home page means its whole host). `www.` and the bare host count as one site, because most sites redirect between them and then link absolutely. Subdomains are no longer followed from a home-page start, so `example.com/` no longer wanders into `docs.example.com`. The same rule (`url_utils.in_crawl_scope`) now decides which pages belong to a crawl when its web source is deleted, when the orphaned-crawl cleanup runs and when a KB sync re-crawls it. Before, those three matched on `source_file_id.startswith(root_url)`, so a page reached through a `www.` link or outside the start path was left behind when its source was deleted, and was given a second document on every sync. The Add web content dialog now names the section a crawl will stay in. Pages that existing crawls already fetched outside their section stay where they are; delete them from the knowledge base by hand. (#2108)
- **An image from a compacted turn can be seen again.** Once compaction summarized the turn that attached an image, the image was no longer in the request, while a PDF attached alongside it stayed readable through `document_read`. On dev, a model asked about one of eight PNGs said it "isn't attached to this conversation". `document_read` now lists the conversation's images and, given an image's upload id, returns its stored compact copy (1,568 px, at most 340 KB). The read counts against the tool round's byte budget, and a text-only model is told it can't view images. The tool's description now names images, which adds 32 tokens to its spec and rewrites the cached prefix once per deployment. A conversation with only images still has no `document_read` (`docs/specs/unified-attachment-delivery.md` §6.2) (#2066)
- **A conversation of images alone keeps them reachable after compaction.** `document_read`, which lists a session's images and returns one by upload id, was injected only for sessions holding a readable document, so a conversation of images had no way back to an image once compaction summarized its turn. Its gate now answers what the session holds (`documents`, `images` or nothing) from the same single upload-row query, so it reads nothing more before the first token. An image-only session gets `document_read` alone (`verify_sources` still needs a document); the agent cache key is unchanged for every other session. A handoff or delivery that carries an image counts on the turn it arrives. The `toolConfig` of an image-only session gains `document_read` from the turn its first image arrives: 696 tokens on Haiku 4.5's CountTokens (869 with the attachments KB), about 1,130 on Haiku 5.5 as measured on dev, read from cache on later turns. New eval cases `attachment_tools.image_after_compaction` and `attachment_tools.image_only_after_compaction` attach sixteen large images, cross Haiku 5.5's 70k hard compaction ceiling (~82–84k), and ask about one image after the cut (#2079)

### 🔒 Security

- **A web crawl no longer requests a non-public address.** It refused only to *store* one, after the request had gone out. httpx followed every redirect hop unchecked, so a public page that 301ed to `169.254.169.254` (EC2 metadata), `169.254.170.2` (ECS task credentials) or an RFC 1918 host was fetched. A discovered link was checked for IP literals only, so a public-looking hostname that resolved to a private address was fetched too, and nothing re-checked the start URL when it was fetched (DNS rebinding). The crawler now follows redirects itself, at most 5 hops, and refuses each hop that names a non-public address before requesting it; robots.txt goes through the same path. Its HTTP client's connection layer (`web_sources/public_transport.py`) resolves each hostname once, off the event loop, refuses it if any address is non-public, and connects to an address it checked, so a rebinding resolver has nothing to swap; TLS still verifies against the hostname. Carrier-grade NAT (`100.64.0.0/10`), IPv4-mapped and NAT64 forms of a blocked address are now refused as well. A link refused this way never becomes a document and gives its page-budget slot back; a start URL refused this way fails. (#2111)

### 📦 Dependencies

| Package | From | To |
|---|---|---|
| `strands-agents`, `strands-agents[bidi]` (backend, scheduled-runs Lambdas) | 1.63.0 | 1.65.0 (#2087) |
| `@angular/*` | 21.2.25 | 22.2.6 (#2041) |
| `@angular/cli`, `@angular/build` | 21.2.27 | 22.2.7 (#2041) |
| `@angular/cdk` | 21.2.14 | 22.2.7 (#2041) |
| `typescript` | 5.9.3 | 6.0.3 (#2041) |
| `ngx-markdown` | 21.2.0 | 22.1.1 (#2041) |
| `vite` (override) | 8.1.x | 8.3.x (#2041) |
| `@analogjs/vite-plugin-angular`, `@analogjs/vitest-angular` | 3.0.0 alphas | removed (#2041) |

- **Angular 22 lands with no behaviour change.** Every v22 default that would change behaviour is switched off explicitly, and two are adopted in their own PRs: OnPush for the chat shell (#2044) and `FetchBackend` (#2047). `paramsInheritanceStrategy` stays `emptyOnly`, and KaTeX goes through `marked-katex-extension`. With 1.65, signed reasoning blocks are no longer merged (harness-sdk#5708), and paused-turn restore drops a stale pending execution. The one request-byte change is a `status` field on Nova tool results, and no curated chat model is Nova (#2041, #2087)

### 🔧 CI/CD

- The terminal client's checks (`scripts/tui/build.sh --check`) run on pull requests that touch `tui/`, `scripts/`, `.github/`, `VERSION` or the file model the TUI reads, instead of only after the merge to `main` (#2070)
- The nightly teardown empties a bucket again before each retry and before a retained bucket's Cloud Control delete. A late ALB log write had orphaned `nightly-develop-alb-access-logs`, which failed every nightly deploy since 2026-11-05 (#2075)
- The CLI device-auth rate-limit tests pin the limiter's clock, so a burst cannot split across two windows on a slow runner (#2112)

### 📚 Docs

- Specs and one-pagers: extraction validation against Vandalizer's Validate & Improve (#2064), a shared decision primitive over Strands' `DecisionModel` (#2095), the email triage and relationships epic (#2099), the idle-return policy with its attribution plan (#2088, #2096), multi-agent patterns synced to Strands 1.65.0 (#2100), and the readout keeping the 50k document budget on 1M-context models (#2107)
- Three Projects workflow examples: award intake, policy revision and teaching evaluations, plus a README **Workflow examples** section (#2077)
- Kaizen: the Strands 1.55 → 1.63 adoption audit and its docs sync (#2084, #2090), the `strands-release-review` skill (#2080), and the `strands-docs` MCP in both Strands skills (#2097)

### 🧪 Tests

- **Eval harness: a scoped distractor no longer fails a right answer, and a provider outage gets one retry.** A new `expect.first_number` check (failure code `first_number`) scores the answer's leading number; `document_qa.large_handbook_borrow_limit` uses it instead of forbidding `40`, which failed Haiku 5.5 and Opus 5.5 for answering 17 and then naming the visiting-scholars limit. `document_qa.budget_indirect_rate` and `document_qa.large_manual_per_diem` use it too, for the same reason. `eval_harness.py run` retries a sample once, in a fresh session after `--provider-retry-delay` seconds (default 30), when its turn ended in a `provider_unavailable` `stream_error`, and records the replaced attempt under `retried`; a second failure is scored as one. `publish` still refuses a run holding such a sample, names it, and points to the new `run --rerun-outages`, which runs those samples again. `RunResult` gains `error_code`, the `stream_error`'s code (eval-harness spec D34, D35) (#2078, #2086)
- The smoke matrix's `duplicate_send_409` sends the duplicate on the first stream's first frame and holds the abort until it answers, so it no longer races the lease release. A FAIL now says whether it was inconclusive or a real gap (#2089)
- Eval harness: `run.file_arms` forces a delivery mode per file, with new `compare_{5,10}_policies_*` cells for the 1M-context budget readout (#2107)

### 🗑️ Removed

Four default-on rollout switches retire (#2081, tracked in #1422), each shipped by 1.24.0 and never turned off in any environment since. Their "on" behaviour stays exactly as it was; only the opt-out goes. None was forwarded through CDK or a workflow, and none was written to the AgentCore Runtime's environment, so no CDK, workflow or Runtime-environment change comes with them.

- **`AGENT_STATUS_LIVE_DRAIN_ENABLED`.** `agent_status` transitions (and the first turn's `session_title`) are always drained while the agent stream is silent, so a running tool is named while it runs. A deployment that set it `=false` loses that opt-out and can no longer go back to draining only between agent events.
- **`AGENT_PREPARING_PHASE_ENABLED`.** A non-resume turn always builds its agent inside the response stream, between the `preparing` and `prepared` `agent_status` frames. A deployment that set it `=false` loses that opt-out and can no longer go back to building the agent before the response opens.
- **`CONFIG_CACHE_ENABLED`.** The model catalog, tool catalog, system-prompt list and connector list are always served from the in-process config cache. `CONFIG_CACHE_TTL_SECONDS` still sets its lifetime. A deployment that set it `=false` loses that opt-out and can no longer read these catalogs from DynamoDB on every request.
- **`ATTACHMENT_TURN_GUARD_ENABLED`.** A turn's attachments are always held to the per-message file count and the combined inline budget before anything is fetched. `FILE_UPLOAD_MAX_FILES_PER_MESSAGE=0` and `INLINE_ATTACHMENTS_MAX_TOTAL_BYTES=0` still turn off each limit on its own. A deployment that set it `=false` loses that opt-out. The legacy planner profile's `turn_guard` field and the file resolver's five-id fallback that only that switch reached go with it.

## [1.36.1] - 2026-11-13

A patch that gets the 1.36.0 release published and turns attachment cards on in our prod. The 1.36.0 Release workflow stopped on a formatting check in a terminal-client test, so v1.36.0 has no tag or GitHub release; 1.36.1 is the first tagged release carrying 1.36.0's changes. No backend changes, no new flags, no manual steps, no GSI changes.

### 🔧 CI/CD

- `tui/tests/test_catalog.py` formatted with `black`, which the Release workflow's `scripts/tui/build.sh --check` failed on after the 1.36.0 merge; no PR workflow checks `tui/`, which is why it reached `main`

### ✨ Improved

- Attachment cards (`features.attachmentCards`, UI only) are on in our prod build (`environment.production.ts`); still off by default

## [1.36.0] - 2026-11-13

Attachments are planned in tokens, per model: one pure planner (`attachment_plan.py`) decides every attachment, its `token` profile (`ATTACHMENT_PLAN_ENABLED`, a rollout switch, default off) budgets documents at half the model's compaction ceiling, sends anything over it on demand or to search, admits 20 files, 20 images and 1,000-page PDFs, and stores documents and images in Memory as handles; this release turns it on in our prod. Voice mode runs the conversation's Agent. The MCP SDK moves to 2.3.0 (protocol 2026-07-28), with form elicitation built dark. Handoffs gain deliveries and files by reference (dev only). Sonnet 5.5 and GPT-6.1 Sol are curated, model ids with no catalog row are refused, and Gateway tools honour "Needs approval". Release eval results are published as a public benchmark and an admin Evaluations page. New flags: `ATTACHMENT_PLAN_ENABLED`, `MCP_ELICITATION_ENABLED`, `FIELD_SET_AUTHORING_ENABLED` (each in development, default off), `ANALYZE_SANDBOX_REUSE_ENABLED` (rollout, default on) and SPA `features.attachmentCards`; none retired; `CDK_FRONTEND_CORS_ORIGINS` removed. Our prod also turns on structured extraction, field-set authoring and source provenance, each still off by default. Manual steps: `backfill_voice_tool_flags.py` per environment, catalog rows for Sonnet 5.5 and GPT-6.1 Sol in prod, and four `production` GitHub variables. No GSI changes.

### 🚀 Added

- **Field-set editor, behind `features.fieldSetAuthoring` (on in dev only).** A skill's edit form gains a **Field sets** section listing each set's title, field count and version, and a field-set file in Supporting files gains an Edit link. The editor at `/customize/skills/{id}/field-sets/new` and `/{name}` shows one card per field in authored order:
  - title, a name derived from it, the type, a three-row "What to look for" box, allowed values (for "One of a list" only) and Optional;
  - Move up / Move down to reorder, with "N of 14 fields" shown and Add field disabled at the ceiling.

  Saving keeps what the form doesn't show (`## Rules`, note columns, prose and extra frontmatter), never changes the version on its own, and offers the next version when the fields change shape. **Edit as markdown** switches over the same file through the backend's validate route, so the SPA never parses the format; it is also where a stored file that no longer parses opens to be fixed. Create and rename refuse a name already in use; delete confirms first. Needs `FIELD_SET_AUTHORING_ENABLED` on app-api (`docs/specs/field-set-authoring.md` PR 3). (#2057)

- **Field-set authoring routes (`FIELD_SET_AUTHORING_ENABLED`, app-api only, on in dev only).** `GET /skills/mine/{skill_id}/field-sets` lists the field sets on a skill the caller owns, from its manifest, without reading any file. `GET …/field-sets/{name}` returns one as structured fields plus its stored markdown. A stored file that no longer parses answers 400 with the parser's message and the markdown, so it can still be opened and fixed. `PUT …/field-sets/{name}` saves either the structured set or raw markdown, and `?validate=true` returns what would be saved without saving it. The parser now reports what it ignores (`read_field_set_file` → `FieldSetLayout`): columns it does not read, prose before and after the table, and frontmatter lines other than `title` and `version`. The writer puts them back, so a save from a form never deletes an author's note column. A save whose file is unchanged writes nothing, and `version` is only ever what the caller sent. Deleting stays the existing resource `DELETE`. No new table, index, RBAC scope or AWS resource; the Runtime is unchanged and extraction's schema and grammar cache are untouched (`docs/specs/field-set-authoring.md` PR 2). The SPA flag `features.fieldSetAuthoring` is added, off, for the editor that follows. (#2055)

- **An artifact share link can follow the latest version.** The share dialog has an "Always show the latest version" checkbox, off by default. A link made with it ticked opens the newest version each time it's opened, including versions written later; an existing pinned link can be switched with **Follow latest** in the dialog's list, keeping its URL. The recipient page says "always the latest version", and the owner's list and the recipient's library say "Latest version". Links shared with Project members always pin one version. The backend stores `follows_latest` on the share rows and resolves the owner's HEAD after the access check on the metadata, render-token and content routes (`_resolve_share_target`); pinned shares are unchanged and cost no extra read. `followsLatest` is optional on `POST /artifacts/{id}/shares` and `PATCH /artifacts/shares/{id}` and appears on share responses. No infra, flag or Lambda change (`docs/specs/artifact-sharing.md` §9). (#2034)

- **Over-budget documents are indexed and searched (`ATTACHMENT_PLAN_ENABLED`, on in dev only; unified-attachment-delivery phase 5).** Under the attachment planner's `token` profile with the attachments KB on, a document the planner would send on demand is also ingested into the `attachments` knowledge base when its facts are written, not only a reference-class one (`attachment_plan.indexes_for_search`). Once indexed it is planned `search`, and a conversation whose on-demand set reaches `SEARCH_STEER_MIN_DOCUMENTS` documents gets one line in the turn's user message telling the model to call `document_read` with `query` first. The overflow readout (`docs/testing/attachment-overflow-search-2026-11.md`) set that threshold to 9, above every set it measured: at 2–8 documents steering to search answered the same and cost more input tokens on Haiku 5.5 and, below 8, on Sonnet 4.6. An over-budget file's guidance keeps `pattern` first. No tool spec or system prompt changes. The conversation's file rows are read in a worker thread that overlaps the agent build. `attachmentPlan` on `C#` rows gains a `conversation` entry, and the prepare Lambda gets `ATTACHMENT_PLAN_ENABLED` while the flag is on. The `attachment_delivery` eval family gains the `search` arm, files attached on later turns, and the `overflow_*` cells. (#2002, #2003)

- **Attachment cards draw images and Drive folders too (`features.attachmentCards`, on in dev only).** A sent message's documents, images and folders now share one layout: one card, a pair, a mosaic for 3 to 5, and a "+N more" tile past five. An image card shows the image full-bleed and opens the message's images in the existing lightbox. A folder card shows its first files with type icons and `Folder · N files · source`. Its **Files** button opens the whole list, and its menu offers Refresh and Save as project. The composer's folder card is drawn the same way and keeps its progress, Connect, Retry and Remove. The folder actions moved into `FolderAttachmentActionsService`, which the old chip now uses too. (#1974)

- **Attachment cards show the real contents of Word, spreadsheet, CSV and deck files.** The prepare Lambda writes `_derived/preview.json`, at most 4 KB, when a file is uploaded (`apis/shared/files/attachment_preview.py`, standard library only, so the Lambda image gains no dependency):
  - a Word file's opening paragraphs;
  - a workbook's sheet names and first rows, or a CSV's first rows;
  - a deck's slide count and the first slide's title and bullets.

  Word files get it from their facts or preparation pass. Spreadsheets, CSVs and decks never reach those passes, so app-api queues `{"action": "preview"}` for them on the same queue. `GET /files/previews?ids=` returns up to 20 at once, owner-scoped: an id that isn't the caller's reads `null`, the same as one with no preview. The SPA batches cards that ask together into one call, and a fresh composer upload asks again after 3 and 6 seconds. Files uploaded before this keep the type skeleton. A rendered slide image is left out: it needs LibreOffice. Display only: nothing reaches a model call or the stored message. (#1977)

- **Attachment cards, behind `features.attachmentCards` (UI only; on in `environment.development.ts`, off locally and in prod).** Attached files are drawn with the browser card's shape: a tray holding the file's preview, then its name and `TYPE · size · status`. The preview shows a PDF's first page, the opening lines of text and Markdown, a CSV's first rows, or a skeleton shaped like a page, sheet or slide. In the composer, a local file previews from its own bytes before the upload finishes. Up to five files sit on one line; past five the line folds into a summary that keeps failed and in-flight files in view. A sent message shows one card, a pair, a two-column mosaic for 3 to 5, and for 6 or more the first three with a "+N more files" tile that expands in place. The shared shell (`app-content-card`) now draws the browser card too, with no visual change. Every route it reads already exists; nothing reaches a model call or the prompt. Images keep their mosaic and Drive folders their own card for now. (#1964)

- **Attachment planner `token` profile** (`ATTACHMENT_PLAN_ENABLED` / `CDK_ATTACHMENT_PLAN_ENABLED`, SPA `features.attachmentPlan`; in development, a rollout switch, default off; on in our prod from this release): attachments are decided in each model's own tokens against `document_budget = 0.5 × chat_ceiling` (`tokens.text × tokenizer_factor`, 1,565 a page for a native PDF), and a document over the budget goes on demand from the row the resolver already read, so nothing is read before the first token; written to the Runtime only while on (#1987, #1988, #2004)
- **More and larger attachments under the token profile:** 20 files, 20 images and 1,000-page PDFs (a PDF over 1,000 pages is refused at `/complete`); images are downscaled at upload into a high and a compact (≤340 KB) copy, with a 20 MB image limit, and fall back to the compact copy when the byte budget runs out (#1992, #1994)
- **Memory stores attachments as handles, not bytes** (token profile): a document's `CreateEvent` payload drops from 4.5 MB to 518 B on the measured case, and documents and images restore byte-identically from S3; a cold restore with images in history adds about 104 ms for 10 compact images (about 350 ms for 10 high ones), accepted 2026-11-11 (#1993, #1996)
- **`GET /files/limits`** reports the active attachment limits; upload admission, the SPA (`AttachmentLimitsService`) and the terminal client all read it, so the TUI now checks size and count before uploading (#1967)
- **Every document gets `facts` on its file row at upload** (token counts, pages; rides the default-on large-document pipeline: one more SQS message per small-document upload to the existing prepare queue; EMF `FileFactsComputed` / `FileFactsMs`) (#1966)
- **Handoffs: deliveries** (`HANDOFFS_ENABLED` / `features.handoffs`, dev only): Bring back result and Send to *{title}* create `DELIVERY#` rows, shown as cards above the composer and sent with a message (up to three, each attached by one conditional write beside the agent build, about 4.5 ms measured on dev and accepted); `POST /sessions/{targetId}/handoffs/send-back`, `…/handoffs/{id}/deliver`, `/sessions/{id}/deliveries/{id}/dismiss` (#2018, #2023)
- **Handoffs: files by reference** (dev only): handed-off and delivered files become read-only reference rows in the receiving conversation (`linked_files.py`), never counted against quota, never inlined, named to the model by one `<file …/>` line each; review-sheet checkboxes, file chips and "From *{title}*" in the Files panel (#2026, #2028)
- **Voice mode runs the conversation's Agent** (#625): an Agent's "Available in voice mode" (off by default) and "Use only this agent's instructions" (on by default) settings, its knowledge sent whole up to `VOICE_KB_MAX_TOKENS` (optional env, default 800,000), and only catalog tools marked `voiceAvailable` (off by default; voice fails closed when the catalog can't be read); a clear message when Bedrock refuses a session at capacity. Needs `backfill_voice_tool_flags.py` (#2056)
- **Voice applies role-based and personal instructions** like a text chat; byte-identical prompt for a user with neither (#2052)
- **MCP form elicitation, backend** (`MCP_ELICITATION_ENABLED` / `CDK_MCP_ELICITATION_ENABLED`, SPA `features.mcpElicitation`; in development, off everywhere): a server whose catalog row sets `elicitationEnabled` can pause a tool call on a form (`mcp_elicitation_required`), and the call is replayed on resume; written to the Runtime only while on (#1953)
- **Structured extraction results render as a table** under the answer (`DocumentExtractionComponent`, `features.documentExtract`, now on in the dev build only) (#1940)
- **Users can pin private Agents**; the pin routes are gated on `AGENTS_API_ENABLED` rather than the marketplace (#1990)
- **Sonnet 5.5 curated** (`us.` $2.20 / $11.00 input/output, $2.75 cache write, $0.11 read; thinking bound like the other 5.5 models); Sonnet 5 demoted (#2045)
- **GPT-6.1 Sol curated** ($2.20 / $11.00, cache read 0.05×, no `none` effort); GPT-6 Sol demoted (#1800)
- **Public benchmark:** `eval_harness.py publish` writes `docs-site/src/data/benchmarks.json` and the README table from a release run; docs-site Benchmarks, Methodology and Reproduce pages; `rescore` and `expect.forbidden_in_code` (#2029)
- **Evaluations page** at `/admin/evaluations` and `GET /admin/costs/ledger/evals` (behind `RELEASE_LEDGER_ENABLED` / `features.releaseLedger`, scope `admin.costs`); `LEDGER#EVAL` rows gain per-case outcomes and `track` (`--track nightly|release|manual`) (#1944, #1928)
- **Eval efficiency table** (tokens, tool calls, duration, first token; advisory, recorded in `LEDGER#EVAL`), a `usage_patterns` family (10 cases), and Sonnet 4.6, Sonnet 5, Sonnet 5.5 and Opus 5.5 baselines (#2025, #2027, #2042, #2054, #1995)
- **Cost diagnostics on `C#` rows:** `toolCalls[].errorKinds` and `outputChars` (rides `COST_DIAGNOSTICS_ENABLED`), and `pastedChars` from an optional `pasted_chars` request field an older Runtime ignores (#2024, #2040)
- **Terminal client: encrypted credential file** for hosts with no keyring (`credential_store` / `AGENTCORE_CREDENTIAL_STORE`) (#2009)

### ✨ Improved

- Thinking folds into the tool rail (#1982); the Word preview shows comments and change authors (#2011); inline code takes a neutral colour (#2017)
- A long quiet turn shows a muted hint at 30 s and at 3 min; amber is kept for a retry or unexplained silence (#2048)
- `analyze_spreadsheet` rejections name what was blocked and what to write instead, and `import time` is allowed; `memory_save` rebases an index save that conflicts only with the conversation's own lines. One `toolConfig` rewrite at deploy: `analyze_spreadsheet` 1,013 → 1,164 tokens, project-harness `memory_save` 790 → 817 (#2038, #2051)

- **Word and PowerPoint charts reach the model as their numbers.** A native Office chart stores its series, categories and values in its chart part, and `apis/shared/files/office_charts.py` now reads them (classic charts and the Office 2016 types: waterfall, treemap, sunburst, funnel, histogram, box and whisker, map). Before, Word wrote `[image: Chart 1]` and PowerPoint wrote nothing; now a chart is a `[chart: Title (column chart)]` line, its axis titles and a markdown table of its series:
  - in a Word document read as text (`docx_to_markdown`), as a block after the paragraph that anchors it, or on one line inside a table cell;
  - in the Word paragraph index (`docx_paragraphs`), on the anchoring paragraph, so `pattern` mode, large Word files and `verify_sources` can reach the values;
  - in `read_powerpoint_presentation`, where it sits, including charts inside groups and Office 2016 charts. The sandbox marks each chart and the host fills it from the same bytes, with the same renderer.

  Percentages and dates are shown in the chart's own format (`45.0%`, `2025-01-01`). Other values are shown as stored, minus float noise. A chart is capped at 100 rows and 12 series and says when it is cut. The Word renderer also now reads `mc:AlternateContent` from its `Choice` only, so a text box's text is no longer written twice. PowerPoint pictures are named by their alt text. No flag: no tool spec changes. A rendered Word document that holds a chart changes once at deploy, so the cached prefix of a conversation already carrying one is re-written once.

### ⚠️ Changed

- **A model provider outage says whose fault it is and offers a one-click resend.** When Bedrock (or OpenAI or Gemini) fails a model call on its side and the automatic retries run out, the reply now names the model and the service that runs it, says the fault is the provider's and not this app's or the user's message, and leaves out the raw provider error, whose "reached max retries: 1" read as if nothing had been retried (it stays in the logs and the event's `detail`). The `stream_error` event carries the new code `provider_unavailable` with `metadata.error_kind`, `model_id`, `model_name` and `provider`; the stream coordinator fills in the model, reading the catalog only on this failure path, never before the first token. The SPA shows an "AWS service issue" label under that reply with a **Try again** button that resends the last message; it is live-only, and a reload shows the reply's text. The terminal client reads `code` as an opaque string, so it is unaffected. Prompted by 2026-11-13, when one model returned `ServiceUnavailableException` on every call for about eight hours. (#2058)

- **A skill's field-set file is checked when it is saved, on every deployment.** A reference file named `field-set.<name>.md` is now parsed by the same parser `document_extract` uses before it is stored. If it does not parse, it is refused with the parser's message: the user and admin upload routes answer **400** where they answered 200, and the agent's `my_skill_write_file` returns the message as an error the model can fix. A file named `field-set.<Name>.md` whose name breaks the naming rule (lowercase words joined by hyphens) is refused too, because extraction would otherwise skip it silently. This applies whether or not `DOCUMENT_EXTRACT_ENABLED` is on, because such a file could never have run, and stored it would fail later in someone else's turn. Other files, other kinds (`asset`, `script`), and files already stored are unchanged; nothing is migrated. Also adds `serialize_field_set`, the writer the field-set editor will use, which refuses any value a field-set file cannot carry rather than saving a different set (`docs/specs/field-set-authoring.md` PR 1). (#2053)

- **Model ids with no catalog row are refused**, wildcard holders included, because they priced to $0 and counted against no quota; a catalog that can't be read still fails open to role grants. A deployment running a hand-entered id, an Agent bound to a deleted row or an API-key caller naming an arbitrary id must add a priced catalog row (#2016)
- **Gateway OAuth accepts only `client_credentials`**: create or update with `authorization_code` / `token_exchange` answers 400; older rows still load (#2015)
- **One attachment planner** (`apis/shared/files/attachment_plan.py`) replaces four selectors in the chat route; its `legacy` profile reproduces the previous rules, and `C#` rows and `GET /admin/costs/sessions/{id}/calls` gain `attachmentPlan` (#1962, #1998)
- **Non-Bedrock providers receive non-PDF documents as text**; `.sql` uploads reach the model; the spreadsheet upload limit rises from 4 MB to 25 MB (`FILE_UPLOAD_MAX_SIZE_BYTES_SPREADSHEET`); too-large errors give the real size and limit (#1960)
- **Structured extraction, field-set authoring and source provenance are on in our prod** (`environment.production.ts`; the backend halves are set on the `production` GitHub environment at deploy). All three stay off by default
- **File responses no longer include `s3Uri`**, so the bucket and key never reach the browser (#2012)
- **MCP App "Waiting for you" now needs protocol 2026-07-28:** the text-match fallback and `McpAppAwaitingSubmissionHook` are removed, so a self-hosted `github-mcp-server` older than 2026-07-28 shows a left-open form as "Failed" (#1951)

### 🐛 Fixed

- **Structured extraction can now run the 14-field sets it always promised.** Bedrock refuses a constrained schema with more than 16 nullable ("union") parameters. The extraction schema made both a field's value and its quote nullable, two unions per field, so a set was refused at its ninth non-enum field, while the parser, the field-set editor and the docs all allowed 14. The quote is now a plain string, empty when the document doesn't state the value, which verification already reads as "no quote". A field costs at most one union, and a "one of a list" field none. A test now counts unions on the schema actually sent. Each field set's first run after this deploy pays one grammar compilation (`docs/specs/structured-extraction.md` §16.9a). (#2063)

- **The admin session cost view no longer fails for a conversation that ran structured extraction or voice.** `document_extract` writes its cost row under `extract:<toolUseId>` and voice under `voice:<n>`, and `GET /admin/costs/sessions/{id}/calls` put that id into an integer field, so one such row returned 500 for the whole session. Those rows now show no message id, and `callKind` names them (`document_extract`, `voice`) through the same rule the release ledger uses. Found while verifying source provenance and structured extraction on dev; results are recorded in both specs (§12.1, §14.1). (#2050)

- **app-api no longer runs PDFium to draw a PDF's attachment thumbnail.** PDFium has crashed app-api tasks in production. The prepare Lambda already opens every PDF at upload, so it now renders page 1 to `_derived/thumb.png` (`apis/shared/files/pdf_thumbnail.py`, PNG encoded with `zlib`, no new dependency) on both its paths: the facts pass for a small PDF and the full preparation for a large one. `GET /files/{id}/thumbnail` keeps its URL and presigns that file. It falls back to the `_thumb.png` app-api rendered for older uploads. When neither exists, it queues `{"action": "thumbnail"}` and answers **202**, and the card asks again after 2, 4 and 8 seconds. A deployment without the prepare queue (large-document attachments off) still renders in-process, as before. No IAM, CDK or flag change: the Lambda already writes `_derived/`, and deleting a PDF now also clears its `_derived/` prefix. (#1972)

- **`toolConfigHash`, the Responses `prompt_cache_key` and the context breakdown now count only what a model is sent.** Since mcp 2.3.0, Strands copies an MCP tool's `outputSchema` onto its registered spec: +77 KB across GitHub's 43 tools, which no formatter sends. Hashing that made `toolConfigHash` rotate with no cache miss behind it, which is a false lead for the cost runbook and for `TOOLCONFIG_MUTATED`. It also moved the Responses cache key on any GitHub schema edit, and overstated GitHub's share of the tool tokens about 2.6×. All three now go through `model_facing_tool_specs` (`apis/shared/models/tool_specs.py`), which a test pins against the Bedrock, OpenAI chat and Responses formatters. Expect one rotation of `toolConfigHash` at deploy for sessions whose tools carry `outputSchema` or `annotations`, and one cache write per live GPT conversation on the Responses transport. Bedrock's `toolConfig` itself is unchanged. (#1955)

- Gateway tools honour their "Needs approval" setting (closes #454) (#2015)
- A provider decline (`content_filtered`, `guardrail_intervened`) gives a fixed notice instead of a blank reply (`DeclinedAnswerHook`; about 30 tokens of history, once) (#2031)
- Compaction and offload estimate documents from their row facts at the model's tokenizer factor instead of bytes/4 (dev repro error −65% → −0.4%), and price replayed reasoning as each model bills it (+22% → +0.4%); cut points can move, prefix bytes don't (#1976, #1991, #2001)
- The `over_ceiling` offload uses the model's own ceiling before the first cut (Haiku 5.5: 50k, was 100k) (#1978); a document without facts yet is planned by the old rules (`facts_pending`) (#1989); the composer no longer warns that an image will be left out under the token profile (#1997)
- `document_read` pattern search finds a PDF match wrapped across lines and searches HTML by rendered line (#1979, #1970); `project_files` / `knowledge_files` reads return the page rather than an offload preview (#1943)
- A forked conversation restores and searches its parent's and root's documents (1–2 more Queries on a fork's cold restore) (#2000, #2006)
- A `.pptx` attachment turns on `create_powerpoint_presentation` under the existing `ATTACHMENT_TOOL_AUTOENABLE_ENABLED` (+2,852 `toolConfig` tokens, only in sessions with a deck) (#1932); a shared handoff file's spreadsheet and deck tools arrive on turn 1, not turn 2, so the prefix is not rewritten (#2033)
- Structured extraction resolves documents and field sets by name (`document_extract` spec 672 → 666 tokens, behind `DOCUMENT_EXTRACT_ENABLED`) (#1941)
- Zoom's Connect prompt works again (#1950); the MCP SSE event cap rises to 16 MiB so GitHub's App forms load (#1956)
- Five Office tools clean an output file name instead of refusing it (#2010)
- Connector, file-source and export access honour one level of role inheritance, as tool grants do; status probes no longer toast (#2013)
- 502s from idle connections: idle timeouts now order CloudFront 30 s < ALB 60 s < uvicorn 75 s, and the SPA retries a presign once on 502/503 (#1999)
- A lone attachment card has room for its name (#1985); handoff relay toast, connector name and `waitingOn` fixes (#2014)
- After the server refuses a fork or rewind because the message is in the compaction summary, Fork and Rewind are hidden on that message and every earlier one; an upload refused for good (a 400 from presign or `/complete`, such as a PDF over 1,000 pages, or the client's own size and type checks) no longer offers Retry (#2065)

### 🔒 Security

- **Outbound requests from the AgentCore Runtime no longer carry the conversation's `session.id`.**
  - **What leaked:** every invocation arrives with W3C baggage `session.id=<runtime session id>`, a stable hash of user and session. ADOT's propagators (`baggage,xray,tracecontext`) injected it into every outbound carrier: the HTTP headers of every httpx/httpx2 request, to third-party MCP servers and every site `fetch_url_content` opens, and, since mcp 2.x, every MCP request's `params._meta`. It carried no content.
  - **The fix:** `install_outbound_trace_policy` (`apis/shared/observability/trace_propagation.py`), called once at Runtime startup, wraps the configured propagator so it injects without baggage and extracts as before.
  - **What stays:** `traceparent` and `X-Amzn-Trace-Id` still go out, so an MCP server can join its logs to the turn's trace. `session.id` stays on our own spans for the AgentCore Observability console. botocore was never affected, because it uses its own X-Ray propagator.
  - **Cost:** nothing on the turn path or in the prompt. No feature flag.
  - **Test:** `tests/security/test_outbound_trace_context.py` pins it on the real MCP wire, headers and `_meta` both. (#1957)
- **The browser sign-in viewer has an origin of its own.** `live-view.html`, where a user types a password into the takeover browser, was served from the mcp-sandbox origin that also runs untrusted MCP App HTML, and the SPA framed it with no `sandbox` attribute, so an App frame on the same page shared its security principal. The viewer now has its own CloudFront distribution and bucket (`BrowserLiveViewConstruct`) on the distribution's default `*.cloudfront.net` domain: no certificate, no DNS record, no deploy variable. app-api returns the origin as `viewerOrigin` on `POST /sessions/{id}/browser/live-view` (new env `BROWSER_LIVE_VIEW_ORIGIN`, app-api only; the AgentCore Runtime's environment is unchanged), and the SPA frames and posts to that origin only, refusing one equal to the MCP App origin. The SPA's `frame-src` gains the new origin. The DCV SDK now lives at `infrastructure/assets/browser-live-view/dcvjs/`. +6 PlatformStack resources. No feature flag. (#1952)

### ⚡ Performance

- `analyze_spreadsheet` reuses one Code Interpreter sandbox per turn, skipping the S3 download, session start, upload, XLSX bootstrap and schema probe on later calls (`ANALYZE_SANDBOX_REUSE_ENABLED`, rollout switch, default on; `ANALYZE_SANDBOX_TIMEOUT_SECONDS`, default 900); its blocking S3 and Code Interpreter calls moved off the event loop, unflagged (#1894)
- The chat route's file resolver reads attachments concurrently and off the event loop, on every deployment (#1994); non-Bedrock document renders moved off the event loop (#1962)

### 🏗️ Infrastructure

- `BrowserLiveViewConstruct`: its own CloudFront distribution and bucket for the sign-in viewer (+6 PlatformStack resources; new app-api env `BROWSER_LIVE_VIEW_ORIGIN`) (#1952)
- Idle timeouts: ALB 60 s and uvicorn keep-alive 75 s (#1999); the prepare Lambda receives `ATTACHMENT_PLAN_ENABLED` while it is on, renders PDF thumbnails and file previews, and skips linked reference rows (#2002, #1972, #1977, #2026)
- No new tables or GSIs; `gsi-inventory.json` is unchanged

### 📦 Dependencies

- **Backend:** `mcp` 1.30.0 → 2.3.0, new `mcp-types` 2.3.0, `httpx2` and `httpcore2` 2.13.1, `truststore` 0.10.4, `idna` 3.15 → 3.20; `pydantic-settings` and `httpx-sse` leave the lock; the scheduled-runs Lambda requirements carry the same pins (#1666)
- **Terminal client:** `cryptography` 50.0.1, now a direct pin (#2009)
- **Frontend / infrastructure (dev only):** `glob` 13.0.6 → 14.0.4 and `minimatch` 10.2.5 → 11.0.5 via `overrides` (#2005), pinned exactly (#2062)

### 🔧 CI/CD

- The nightly eval runs every model in `EVAL_MODEL_IDS` (Haiku 5.5 and Opus 5.5 by default, Sonnet 5.5 added) (#2043, #2054) and installs uv with the pinned `setup-uv` action (#1945)

### 📚 Docs

- `docs/specs/unified-attachment-delivery.md` with its removal plan, per-model budget and readouts; the Bedrock document-ceilings probe (`probe_bedrock_document_ceilings.py`) (#1954, #1959, #1961, #1971, #1980, #1984, #1986)
- README and docs home lead with governance; new `configuration/governance` page (#2032)
- Specs and readouts: handoffs §4.9 files by reference (#1942), quota-request open questions decided (#1949), idle-compaction cost replay (#1882), idle-return context sizing (#2039), model fallback profiles (#2059), admin model assignments (#2060)

### 🧪 Tests

- Eval harness EH-4 to EH-8: attachment, project-agent, project-memory, skill-outcome and terminal-client families, a second eval user, and the `attachment_delivery` family with its arms and cells (#1931, #1933, #1934, #1936, #1938, #1963, #1968, #1975)

### 🗑️ Removed

- **`CDK_FRONTEND_CORS_ORIGINS` (`frontend.additionalCorsOrigins`).** The SPA distribution built an origin list from it and then wrote nothing, so the setting has had no effect. The SPA is served, not a cross-origin caller, and app-api is same-origin behind `/api`. A deployment that sets the variable or the context key can drop it; synth ignores it. `CORS_ORIGINS` and the other `CDK_*_CORS_ORIGINS` extras are unchanged. (#2037)

## [1.35.0] - 2026-11-08

Contract redlining in the Word tools is finished: `redline_word_document` inserts and deletes whole tracked paragraphs and can leave changes it cannot place as ACTION NEEDED comments, and a new `compare_word_documents` turns a counterparty's clean revised copy into a redline of the original. All four ship under the existing `WORD_TRACKED_CHANGES_ENABLED` switch with no flag of their own, and grow the Word family's tool spec by about 1,000 tokens (`redline_word_document` 568 → 1,152, `compare_word_documents` 419), one cached `toolConfig` rewrite at deploy for users with the Word tools. The release ledger is complete: read-only admin routes under `/admin/costs/ledger/*`, eval and smoke results published into the ledger, a Releases tab on `/admin/costs`, and a terminal readout script plus `/release-readout` skill. Flags: one new SPA field, `features.releaseLedger` (in development, default off, the SPA half of the existing `RELEASE_LEDGER_ENABLED`); no default changes, none retired. Manual steps: none required; this is the first release prod can turn the ledger on from (runbook in `docs/specs/release-ledger.md` §7.2). No GSI changes; no dependency changes.

### 🚀 Added

- **Release ledger admin API** (behind `RELEASE_LEDGER_ENABLED`, `admin.costs`): `GET /admin/costs/ledger/versions`, `series`, `tools`, `agents`, `projects`, `quality`, `readout` and `export` (NDJSON) over the `LEDGER#` rows; known partitions only, never a scan; TTFT percentiles read from CloudWatch at read time; auth answered before the flag's 404; `/admin/feedback/fleet` gains a `version` arm (#1906)
- **Eval and smoke results in the ledger.** `eval_harness.py score --publish` writes a `LEDGER#EVAL` row and `smoke_turns.py --publish --prefix <p>` a `LEDGER#SMOKE` row, keyed by the Runtime build that served the turns, idempotent and content-guarded; `smoke_turns.py --auth eval-user` signs in as the seeded eval user (#1908)
- **Releases tab on `/admin/costs`** (in development, default off: SPA `features.releaseLedger`, the SPA half of `RELEASE_LEDGER_ENABLED`). Version strip, candidate-against-baseline compare header with caveats first, KPI cards, a trend chart with version bands, tools, agents and projects tables, a quality panel with no composite score, and JSON / NDJSON exports (#1921)
- **`backend/scripts/release_readout.py` and the `/release-readout` skill.** A caveats-first `readout.md` + `readout.json` from the readout route's own handler (or a deployed route, a saved response, or an export), and a skill that turns it into a ship / watch / investigate verdict; the release skill now asks for the outgoing release's readout in each release PR (#1923, #1930)
- **`redline_word_document` inserts whole paragraphs** (on wherever `WORD_TRACKED_CHANGES_ENABLED` builds the tool; no new flag). A change can give `insert` ("after" / "before") and `paragraphs` instead of `replace`; each new paragraph is a tracked insertion, paragraph mark included, copying the style, numbering and run formatting of the paragraph its `like` names, so a new numbered section or list item takes the next number and Reject All leaves no empty paragraph. Every call now also checks that its edited paragraphs read as before once its own revisions are rejected. The tool spec grows by 285 tokens (568 → 853, Bedrock CountTokens), so the first turn after the deploy rewrites the cached `toolConfig` once for users with the Word tools. Verified in Word for Mac and LibreOffice (#1922)
- **`redline_word_document` can leave changes it cannot place as comments** (wherever `WORD_TRACKED_CHANGES_ENABLED` builds the tool; no new flag). A new optional `if_unplaced` argument: `"fail"` (the default) keeps the all-or-nothing call, and `"comment"` turns each change the document defeats (wording not found or ambiguous, a hyperlink or field in the way, an overlap) into an "ACTION NEEDED —" comment on the paragraph it most likely meant and saves the rest, listing applied and commented changes apart. Placed changes are written exactly as in `"fail"` mode. The tool spec grows by 151 tokens (853 → 1004, Bedrock CountTokens), so the first turn after the deploy rewrites the cached `toolConfig` once for users with the Word tools (#1924)
- **`redline_word_document` deletes whole paragraphs** (on wherever `WORD_TRACKED_CHANGES_ENABLED` builds the tool; no new flag). A change can give `delete: "paragraph"`, optionally with `through` (wording of a later paragraph in the same container), instead of `replace`: every run moves into `w:del` and each paragraph mark is a tracked deletion too, so Accept All removes the paragraphs and the list items or sections after them renumber, rather than leaving an empty paragraph that keeps its number. Where no paragraph follows (end of a cell or of the document, before a table) the deletion takes the previous paragraph's mark when the two are formatted alike, and refuses otherwise. The redline self-check (every call) now compares paragraph marks and properties as well as wording. Checked in Word for Mac and LibreOffice. Works with `if_unplaced: "comment"`: a deletion the document defeats becomes its ACTION NEEDED comment, and no comment ever sits in a paragraph whose mark the call deletes. The spec grows 1004 → 1152 tokens (CountTokens), one `toolConfig` rewrite at deploy for users with the Word tools (#1927)
- **`compare_word_documents` turns a clean revised copy into a redline** (a new Word tool beside `redline_word_document`, under `WORD_TRACKED_CHANGES_ENABLED`; no new flag). Given an original and a revised `.docx` with no tracked changes, it writes the revised wording into a copy of the original as tracked changes by `Counterparty` (or a name the user gives) and returns the list of changes: reworded paragraphs marked word by word in the original's formatting, removed and added paragraphs as whole tracked paragraphs (the same deletions and insertions `redline_word_document` writes), tables with an unchanged grid compared cell by cell, and a comment for what cannot be marked (a changed table grid, a change inside a hyperlink or field). Documents that already have tracked changes are refused. Every call checks that Accept All reads as the revised copy and Reject All as the original. The new spec adds 419 tokens (Bedrock CountTokens; the Word family 2,928 → 3,347) to `toolConfig`, one rewrite of the cached prefix at deploy for users with the Word tools. Verified in Word for Mac and LibreOffice (#1929)

### 🐛 Fixed

- The release-ledger backfill could count a live-ledgered turn twice, because a cost row's timestamp precedes `firstLiveAt`; live writes now mark the `C#` row `ledgered: true` in the same `put_item`, and the backfill never adds a marked row (#1904)

### 🏗️ Infrastructure

- `ReleaseLedgerMetricsRead` (`cloudwatch:GetMetricData`) on the existing app-api managed policy, only while `CDK_RELEASE_LEDGER_ENABLED` is on; `backend/evals/tool_spec_tokens.json` copied into the app-api image (#1906)

### 🔧 CI/CD

- The nightly dev eval job also runs the turn smoke matrix as the eval user, and both publish into dev's ledger where `CDK_RELEASE_LEDGER_ENABLED` is on; the summary gains a "Turn Smoke (dev)" row (#1908)

### 📚 Docs

- `docs/specs/word-tracked-changes.md` §3a–§3d and §4a–§4d (insertions, unplaced comments, deletions, compare); `docs/specs/eval-harness.md` §15 (phase 2 coverage across surfaces) and §16 (phase 3 Evaluations page) (#1926); `docs/specs/release-ledger.md` §5.4, §6.5, §7.1–§7.2; CLAUDE.md says when a change does not need its own feature flag (#1925)

## [1.34.0] - 2026-11-07

Long document work on Claude Opus 5.5 stops failing: reasoning streams as a summary instead of a silent gap that hit the 120 s read timeout, the read timeout itself is 600 s, Continue sends a user turn on models that refuse an assistant prefill, a conversation stays within Bedrock's five non-PDF documents, duplicate attachment names are avoided across turns, a tool round's page reads fit one Memory event, a young conversation compacts at the hard ceiling, and the Opus 5.5 output default is 64K. Agents gain a response-strictness setting, a `knowledge_files` tool and a Designer mode line; the Word tools can run a bound skill's script; the composer shows the attachment budget before send; knowledge-base uploads accept 50 MB; admins search users by fragment; API-key callers get prompt caching; and a release ledger stamps every image and cost row. Flags: four in development, default off (`AGENT_KNOWLEDGE_FILES_ENABLED`, `WORD_SKILL_SCRIPTS_ENABLED`, `CONVERSE_DOCUMENTS_AS_TEXT_ENABLED`, `RELEASE_LEDGER_ENABLED`, plus SPA `features.knowledgeBaseMode`) and three default-on rollout switches (`CONVERSE_DOCUMENT_CAP_ENABLED`, `INLINE_BUDGET_BY_REFERENCE_ENABLED`, `AGENTCORE_MEMORY_COMPACTION_TAIL_TOKEN_BOUND_ENABLED`). Manual step: run `backfill_model_output_caps.py` on every environment that already has Claude Opus 5.5 in its catalog. No GSI changes; no dependency changes.

### 🚀 Added

- **Response strictness on Agents** (issue #112). `responseStrictness` (`strict` / `balanced` / `flexible`) appends a grounding rule to the Agent's instructions; balanced leaves the prompt byte-identical; part of version snapshots and the marketplace review diff (#1891)
- **`knowledge_files` for Agents** (in development, default off: `AGENT_KNOWLEDGE_FILES_ENABLED` / `CDK_AGENT_KNOWLEDGE_FILES_ENABLED`, Runtime only; on in our production). A non-project Agent lists its Knowledge and reads one document by name when the knowledge base is too large to send whole (#1915)
- **Knowledge-base mode line** (in development: SPA `features.knowledgeBaseMode`). `GET /assistants/{id}/knowledge-base/mode` tells an author whether the knowledge base is sent whole or searched, and why, including which single document is over the budget (#1915, #1917)
- **Word tools run a bound skill's script** (in development, default off: `WORD_SKILL_SCRIPTS_ENABLED` / `CDK_WORD_SKILL_SCRIPTS_ENABLED`, Runtime only). `create_word_document` and `modify_word_document` accept `skill_name`, `path` and `params` and run the skill's `scripts/*.py` inside Code Interpreter instead of the model retyping it (#1914)
- **Documents as text on Converse** (in development, default off: `CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` / `CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED`, Runtime only; on in our `development` and `production` environments). docx, txt, md, csv and html attachments reach a Converse model as rendered text; PDFs stay native; stored messages unchanged (#1907)
- **Release ledger** (in development, default off: `RELEASE_LEDGER_ENABLED` / `CDK_RELEASE_LEDGER_ENABLED`). `APP_VERSION` / `APP_BUILD` baked into every image and stamped on cost rows, EMF records, `/health`, `/ping` and eval runs; a `LEDGER#DEPLOY` marker per build; `turnOutcome` and `emptyAnswer` on `C#` rows; tool census payload sizes; `LEDGER#VERSION` and monthly `LEDGER#MODEL` / `TOOL` / `AGENT` / `PROJECT` rollups while on (#1888, #1898, #1899)
- **Composer shows the combined attachment budget before send.** Files that will not fit a message's 7 MB inline budget are named before the send, and an over-budget document is read by reference instead of dropped (rollout switch `INLINE_BUDGET_BY_REFERENCE_ENABLED`, default on) (#1912)
- **Prompt caching on `/chat/api-converse`.** A `cachePoint` after the system prompt and after the last message, so API-key callers pay cache-read rates for a repeated prompt and a client-held conversation (#1889)
- **Admin user search by fragment.** `GET /admin/users/search` and `GET /admin/users/domains/list` rank exact, prefix, contains, all-words and typo matches from a per-task in-memory index bounded by `ADMIN_USER_INDEX_MAX_ROWS` (issue #1874) (#1885)
- **Knowledge-base uploads up to 50 MB** on managed knowledge bases. One server-side limit, `KB_UPLOAD_MAX_FILE_BYTES` from `CDK_KB_UPLOAD_MAX_FILE_BYTES` (default 52,428,800, the Bedrock per-file limit); the SPA reads it as `kbUsage.maxFileBytes`; classic knowledge bases keep their 20 MB processing limit (#1916)
- `.sql` files accepted as chat attachments and knowledge-base files (issue #1883) (#1887)
- Pin and Unpin in the conversation title menu (#1884)
- Two CloudWatch alarms: `model-read-timeouts` and `chat-stream-upstream-drops` (#1895)

### ✨ Improved

- **Claude Opus 5.5 writes up to 64,000 output tokens per call by default** (was 32,000; the card allows 128,000). Applies to newly added catalog rows; an existing row changes with `backfill_model_output_caps.py` or an admin edit under Admin → Models. Haiku 5.5 stays at 32,000 because of its 100K input price step (#1911)
- A response cut at the output limit says so, in the chat and in the `max_tokens` `stream_error`: "Cut off at the model's output limit. Continue picks up where it stopped." (#1911)
- **Opus 5.5 and Haiku 5.5 stream summarized reasoning** with the `drop_block` binding, so a long think no longer sits silent; measured as no prompt-cache re-write (#1890)
- Reasoning block redrawn as a tool-rail sibling with a shared shimmer that honours reduced motion; the loading label reads "Reasoning" (#1890)
- Chat markdown typography tightened; code-block colours follow light and dark themes (#1879)
- A spreadsheet or deck no longer disqualifies a knowledge base from full-context mode; the budget is settable from CDK as `CDK_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS` (#1915)
- A tool round's `document_read` page reads share `DOCUMENT_READ_MAX_BATCH_BYTES` (7 MB) so one Memory event never exceeds its 10 MB quota; `next_start` continues the range (#1900)
- Compaction's protected tail is bounded by tokens and a young conversation cuts at the hard ceiling (rollout switch `AGENTCORE_MEMORY_COMPACTION_TAIL_TOKEN_BOUND_ENABLED`, default on) (#1910)

### 🐛 Fixed

- "Agent force-stopped: … Read timed out" on long Opus 5.5 turns: `RETRY_READ_TIMEOUT` 120 → 600 s, app-api proxy read 660 s, read timeouts no longer retried, and the error names the phase it failed in (#1895)
- A follow-up queued during a turn that then failed was sent on its own; it now returns to the composer with a "Follow-up not sent" toast, and the empty assistant bubble a failed call left behind is dropped (#1913)
- Continue failed on Claude 4.6 and later ("does not support assistant message prefill") and restarted the answer on GPT Responses models; both now send a fixed user turn (#1903, #1909)
- After Continue, the continued answer no longer splits around a user bubble the user never typed, and message ids stay aligned with the server; `GET /sessions/{id}/messages` marks the continue prompt `continuation: true` (#1911)
- Two same-named attachments across turns force-stopped every later turn on a warm agent; names are now unique across the live conversation (#1902)
- "You can't include more than 5 documents in a request" on a warm conversation: a per-call projection keeps the first five non-PDF documents native and sends the rest as text or a stub (rollout switch `CONVERSE_DOCUMENT_CAP_ENABLED`, default on) (#1905)
- Admin User Lookup matched only a whole email address (#1885)
- 403 toasts on the tools pages for tools the user cannot reach, and request URLs in toast details (issue #1873) (#1884)
- A `.sql` upload got a 403 from S3; the PUT now uses the presigned Content-Type (#1887)
- A knowledge-base object refused for size after passing presign stayed in S3 until its agent was deleted; the ingestion consumer now deletes it (#1918)
- The Designer mode line mislabelled a single oversized document as having no text (#1917)
- Test flakes: the device-grant authorize test's moto transaction race and an unbounded MCP session-heal turn (#1896, #1901)

### ⚠️ Changed

- `RETRY_READ_TIMEOUT` defaults to 600 s (was 120); the app-api proxy read timeout is 660 s (was 300); a read timeout is no longer retried. A deployment that pinned `RETRY_READ_TIMEOUT` keeps its value (#1895)
- Opus 5.5 and Haiku 5.5 requests always carry a `thinking` dict (`summarized`, `drop_block`) unless the caller set one (#1890)
- A Converse request is projected per call for the document cap, so the wire request can differ from the stored message (#1905)
- The knowledge-base per-file limit is 50 MiB by default (was 10 MB in the SPA); `CDK_KB_UPLOAD_MAX_FILE_BYTES=10485760` restores the old limit (#1916)

### 🔒 Security

- Error toast details no longer expose request URLs; admin user search returns generic error detail (#1884, #1885)

### 🏗️ Infrastructure

- Two new CloudWatch alarms in `AiPathAlarmsConstruct`, threshold `CDK_OBSERVABILITY_CHAT_STREAM_DROP_THRESHOLD` (default 5/h) for the drop alarm (#1895)
- The kb-migration ingestion consumer gains `s3:DeleteObject*` on `assistants/*/documents/*`, the only IAM change (#1918)
- New CDK config: `agentKnowledgeFiles`, `wordSkillScripts`, `converseDocumentsAsText`, `releaseLedger`, `assistantKbFullContext.maxTokens`, `managedKb.uploadMaxFileBytes` (1..50 MiB, synth fails otherwise). New Runtime variables are written only while on, so the default spends none of the Runtime's 2,560-byte environment budget (#1907, #1914, #1915, #1916, #1899)
- Every container image rebuilds on this release: `VERSION` joins each image's hash manifest and `APP_VERSION` / `APP_BUILD` are build args (#1888)

### 🔧 CI/CD

- `build-one.sh` passes `APP_VERSION` and `APP_BUILD` build args; `build-and-push-if-changed.sh` substitutes the content hash; `load-env.sh` and `platform.yml` forward `CDK_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS`, `CDK_AGENT_KNOWLEDGE_FILES_ENABLED`, `CDK_RELEASE_LEDGER_ENABLED`, `CDK_WORD_SKILL_SCRIPTS_ENABLED`, `CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED`, `CDK_KB_UPLOAD_MAX_FILE_BYTES`, `CDK_OBSERVABILITY_CHAT_STREAM_DROP_THRESHOLD` (#1888, #1895, #1907, #1914, #1915, #1916, #1899)

### 📚 Docs

- New spec `docs/specs/release-ledger.md`; compaction thresholds §3.2; document-context-offload, skill-creator and turn-path-ttft updates; a force-stop row in `docs/testing/smoke-regression.md`; docs-site pages for models, users, feature flags, agents, API keys and knowledge bases; kaizen research 2026-11-06 (#1886, #1888, #1899, #1910, #1913, #1914, #1915, #1916)

## [1.33.0] - 2026-11-04

Ask for more quota, hand work off with a model-written brief, see the account's AWS limits, and turn meetings into GitHub Project items. Every new feature is behind an in-development flag, off by default. Roles gain system instructions, Haiku 5.5 is curated, and app-api's DynamoDB grants are prefix-scoped. No GSI changes; no backfills.

### 🚀 Added

- **Quota requests, extensions and chargeback** (in development: `QUOTA_REQUESTS_ENABLED` / `CDK_QUOTA_REQUESTS_ENABLED`, `features.quotaRequests`). Users request more quota from the composer, the blocked state or Settings → Usage; admins grant additive extensions that stack on the resolved tier, and a chargeback report closes its ledger lazily. app-api only (#1813, #1815, #1821, #1829, #1831)
- **Handoffs, SPA and brief** (in development: `HANDOFFS_ENABLED`, `features.handoffs`; `HANDOFF_BRIEF_ENABLED` / `CDK_HANDOFF_BRIEF_ENABLED`, `features.handoffBrief`). Review sheet, background send and handoff row; a brief the source's own model writes from its prompt cache; relayed prompts; inbox entries and browser notifications (#1748, #1849, #1854, #1859, #1863)
- **AWS Limits admin page** (in development: `AWS_LIMITS_ENABLED` / `CDK_AWS_LIMITS_ENABLED`, `features.awsLimits`). Service Quotas with usage, 7-day peaks, Bedrock model usage and increase requests; Service Quotas IAM exists only while on (#1842, #1866, #1875)
- **Meeting transcripts to GitHub issues** (in development: `MEETING_TASKS_ENABLED` / `CDK_MEETING_TASKS_ENABLED`, Runtime only). Tool families `google_calendar_meetings`, `zoom_meeting_transcripts`, `github_issues_local`, seeded off and not public (#1822, #1836, #1840)
- **Project file readiness** (in development: `PROJECT_FILE_READINESS_ENABLED` / `CDK_PROJECT_FILE_READINESS_ENABLED`, `features.projectFileReadiness`). A strip above a project composer and a per-turn note naming files the model cannot see yet (#1838, #1839)
- **AgentCore Web Search as a Gateway connector**, and a default of 5 results behind `WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED` / `CDK_WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED` (in development, Runtime only) (#1819, #1817)
- **Role system instructions.** `AppRole.system_instruction` (8,000 chars) composed into plain chats between the base prompt and the active mode; admin role editor field (#1864)
- **Claude Haiku 5.5 curated**, with the preserved-thinking `drop_block` binding (#1853)
- Connector picker offers all 24 AgentCore OAuth vendors; Entra tenant ID on Microsoft connectors; the OAuth connector picker on built-in tools (#1867, #1830)
- Delegated admins: a models admin can add a curated model; a read-only role list feeds role pickers (#1857, #1858)
- Eval harness: large-document cases, judge model controls, orphan sweep, nightly track against dev, Haiku 5.5 baseline (#1810, #1812, #1820, #1865)

### ✨ Improved

- Handoff brief input is billed at the prompt-cache read rate (#1849)
- AWS Limits starts on Adjustable only with a Hide unused toggle (#1875)
- `resolve_turn_agent` and the prompt-composition phases extracted from the inference route (#1847)

### 🐛 Fixed

- A new Agent's or Project's files no longer wait up to 15 minutes at "Setting up"; the first upload invokes the migration worker directly (#1837)
- Reading a project file that is not ready returns a result instead of failing the call; the readiness strip counts failures, keeps polling and passes AA contrast in dark mode (#1839, #1841)
- A quota decision shows at once; a revoked extension on an approved request is labelled (#1816)
- A cancelled handoff brief is metered as an estimate (#1856); the notification bell no longer under-counts (#1862)
- Admins are told why AgentCore rejected a connector config; the connector list is no longer stale across tasks (#1871, #1872)
- Sidebar session lists get their own drop-list ids, so dragging works with pinned Agents (#1823)
- Nightly teardown retries a failed stack delete; `destroy.sh` empties buckets itself; `log_success` defined in `managed-kb.sh` (#1844, #1808)

### ⚠️ Changed

- A client-supplied `system_prompt` on `/chat/stream` is ignored outside `preview-` sessions (#1864)
- The local GitHub tool family id is `github_issues_local` (#1836)

### 🔒 Security

- Dependabot alerts patched (`pyasn1`, `@hono/node-server`); unused `authlib` removed (#1848)

### 🏗️ Infrastructure

- app-api's DynamoDB grants are scoped by table-name prefix and the Runtime's are compacted; expect ~30–40 s of `AccessDenied` on the role while the policy propagates (#1806)
- Four SSM parameters nothing read are dropped

### 📦 Dependencies

- `strands-agents` 1.61.1 → 1.63.0 (#1850); `aws-opentelemetry-distro` 0.19.0 → 0.22.0; `pyasn1` 0.6.4 → 0.6.5

### 📚 Docs

- Docs-site and README rewritten for a public-sector audience; new specs for quota requests, the handoff brief, meeting tasks, spoken audio, and rewind's long-term-memory residue (#1855, #1860, #1861)

## [1.32.0] - 2026-10-30

The terminal client becomes a first-class way in: `aps-tui` signs in with the same session as the browser (device authorization), holds a real conversation with the agent, reaches projects, Agents, skills and saved conversations, and can run tools on the user's own machine with their approval. Conversations can be rewound to an earlier message or forked from one (in development, default off; on in our dev and prod environments). Every skill bound on a Shared Project now runs for every member, and the agent can list and read a project's Files by name. Agents can be duplicated and pinned to the sidebar. Two production app-api task deaths are fixed at the root (a PDFium crash and a 3.5-minute event-loop block), with a faster health check and a new event-loop lag alarm around them. An evaluation harness drives a golden set through dev and scores it against a committed baseline. **Three things need attention:** the load balancer now accepts traffic only from CloudFront (`CDK_ALB_RESTRICT_TO_CLOUDFRONT`, default on), one backfill (`backfill_project_skill_adders.py`) must be run on each environment with projects, and the bootstrap seed should be re-run so the `web_research` skill picks up its new description. New flags: `SESSION_REWIND_ENABLED` and `SESSION_FORK_ENABLED` (default off; set on in `development` and `production`). No GSI changes.

### 🚀 Added

- **Terminal client (`aps-tui`), session-native.** The `tui/` package (renamed from `agentcore-tui`) now talks to the same App API as the web app with a real platform session: streaming turns, the server's model and tool catalogue, saved conversations, Shared Projects (`/project`), Agents (`/agent`), skills (`/skills`, `/<skill>`), conversation modes, effort, attachments and artifacts, all through slash commands (`/help`). Interrupts (tool approval, `ask_user_question`, OAuth consent) are answered in the terminal. A wheel and `SHA256SUMS` are attached to every GitHub Release and installed with `uv tool install`; first launch asks for the deployment's address and signs in through the browser (#1788, #1792)
- **Client-executed tools.** The terminal declares five tools (`workspace_info`, `run_command`, `read_file`, `list_directory`, `write_file`) that run on the user's machine; the model sees them as `local_*`. Each call is shown before it runs (`y` / `n` / `a` for the session). Off with `/tools local off`. Backend: `client_tools` and `client_surface` on the invocation request, a new `client_tool_call` SSE event, and a `client_tool` interrupt kind. The web app's prompt, `toolConfig` and agent cache key are byte-identical to before (#1770, #1775)
- **CLI device authorization** (RFC 8628): `POST /auth/cli/authorize`, `GET /auth/cli/verify`, `POST /auth/cli/token` on app-api, with the browser finishing on the normal Cognito Hosted UI login. The CLI then presents `Authorization: BFF <sealed>`; header sessions never set cookies and are CSRF-exempt. Rows live in the existing BFF sessions table; no new table, index or flag. Optional overrides: `DEVICE_GRANTS_TABLE_NAME`, `BFF_CLI_VERIFICATION_URL` (#1770)
- **Conversation rewind** (in development, default off: `SESSION_REWIND_ENABLED` / `CDK_SESSION_REWIND_ENABLED`, `features.sessionRewind`). "Rewind to here" on a user message hides it and everything after it and puts its text back in the composer. `POST /sessions/{id}/rewind`; a `rewind` span on the session row; nothing in AgentCore Memory is deleted. A warm agent's history is cut in place so the retained prefix reads from the prompt cache (#1768, #1789)
- **Conversation fork** (in development, default off: `SESSION_FORK_ENABLED` / `CDK_SESSION_FORK_ENABLED`, `features.sessionFork`). "Fork from here" starts a new conversation holding everything before that message. `POST /sessions/{id}/fork`; the fork runs in the parent's Runtime microVM and its first turn is seeded from the parent's live history. `SessionMetadataResponse` gains `rootSessionId` and `forkedFrom` (#1768, #1789)
- **Copy and sent time on user messages.** A hover action row under each user bubble with the sent time and a Copy button. Not flag-gated (#1768)
- **Every skill bound on a Shared Project runs, and shows, for every member.** `PUT /projects/{id}/skills` stamps the saver on each newly bound skill (`addedBy`), and a skill runs for a member when its author is the person who added it. New `GET /agents/{id}/skills` returns the bound skills resolved for the viewer, and the composer's `/` menu reads it. Bindings made before this release need the backfill (#1780, #1781)
- **`project_files` tool.** On every project conversation the agent can list a project's Files and read one by name (paged at 48 KB). Built without a flag or grant; adds about 273 tokens to a project harness's `toolConfig` once (#1774)
- **Duplicate an Agent.** `POST /agents/{id}/duplicate` makes a private "Copy of …" owned by the caller from the editable draft; the knowledge base, shares, listing, pins and versions are not copied. A Duplicate button on My Agents and an "Existing agent" option in the start-from-template dialog (#703)
- **Pinned Agents in the sidebar**, above pinned conversations. Click starts a chat; unpin from the menu or by dragging out. Reuses the existing `/agents/pins` routes (#712)
- **Evaluation harness.** `backend/scripts/eval_harness.py` drives a 57-case golden set (`backend/evals/cases/`) through a deployment as a dedicated eval user, scores it with pure functions against a committed per-model baseline, and exits non-zero when a gating family regresses. LLM judges (`strands-agents-evals` 1.7.0, dev extra) are advisory. `scripts/seed_eval_user.py` creates the `eval_harness` role, the `eval-harness` Cognito user and an SSM SecureString, and is opt-in. The nightly pipeline runs it non-blocking (#1782, #1794, #1796)
- **Event-loop lag watchdog** on app-api: `EventLoopLagMs` EMF metric and a `{prefix}-app-api-event-loop-lag` alarm (over 2 s, 2 of 3 minutes) (#1795)
- Smoke matrix row `empty_final_call` (#1790)

### ✨ Improved

- **A dead app-api task is replaced in about 20 s, not 90.** ALB and container health checks every 10 s with an unhealthy threshold of 2; the SPA retries a GET once on a gateway 502/503/504, never a POST or an SSE stream (#1795)
- **Project conversations point at the project's tools and skills.** The composer's Tools and Skills menus link to `/projects/:id/tools` and `/skills` instead of Customize, say where a project's skills are chosen, and a project with no instructions now gets the project guidance (#1766, #1779)
- A skill created under Customize → Skills appears in a project's Skills page and the Agent form without a reload (#1779)
- `verify_sources` no longer needs an `upload_id` the model can't see: a missing id resolves to a unique filename match or the session's only document (#1784)
- The seeded `web_research` skill's description says when to load it; on dev, Sonnet 4.6 went from loading it in 3 of 9 research requests to 9 of 9. Reaches a deployment on the next bootstrap seed (#1783)
- ALB 5xx and connection-error alarm descriptions point at the stopped task's exit code first (#1793)
- Both backend images set `PYTHONFAULTHANDLER=1`, so a native crash leaves a Python traceback (#1795)

### ⚠️ Changed

- **Breaking: the load balancer accepts traffic only from CloudFront.** `CDK_ALB_RESTRICT_TO_CLOUDFRONT` (default `true`) limits the ALB security group to the `com.amazonaws.global.cloudfront.origin-facing` managed prefix list on 443 (80 without a certificate). Requests sent straight to the ALB hostname time out; every client must use `https://{CDK_DOMAIN_NAME}/api/…`. Set it to `false` to keep the old `0.0.0.0/0` rules (#1746)
- **Breaking for pre-release TUI installs:** the package, module, command and config paths are `aps-tui` / `aps_tui`; reinstall from the release wheel (#1788)
- A GitHub Release now requires the TUI build and tests to pass (`build-tui` job) (#1788)
- Project members now run and see skills that editors authored and added (#1780)
- The base prompt no longer names a "knowledge base search" tool; it says the knowledge base is searched automatically. One-time prompt-cache re-write (#1777)

### 🐛 Fixed

- **app-api tasks died with exit 139.** PDFium is not thread-safe, and two PDFs parsed for their digests at the same time crashed the process. Every pypdfium2 call now runs behind one process-wide lock (#1793)
- **app-api stopped answering `/health` for 3.5 minutes while an Agent with 41 documents was deleted.** Synchronous S3 Vectors calls, including a full-index scan, ran on the event loop; they now run off it, and a managed-KB document skips the scan it never needed (#1793)
- **An empty model call stole the previous call's cost row.** Bedrock streams no `messageStart` for an empty response, so its usage overwrote the earlier call's slot. Each call now gets its own `C#` row (#1785)
- A conversation deleted while its turn streamed came back to the sidebar; deleted rows now refuse writes and a repeat delete strips leftover index keys (#1765)
- A dismissed connector sign-in prompt returned on the next conversation and every reload; dismissals are kept per user in localStorage until consent succeeds (#1760)
- Strands rejected every client-tool call ("Field required: arguments") before the interrupt could fire (#1775)

### 🔒 Security

- ALB ingress restricted to CloudFront (see Changed) (#1746)
- 11 of 12 open Dependabot alerts resolved: `brotli` 1.2.0 → 1.2.1 (critical, tests/load), `undici` → 8.12.3 (docs-site), `fast-uri` 3.1.8 → 3.1.9 and `body-parser` 2.3.0 → 2.4.0 (frontend), `brace-expansion` 5.0.9 → 5.0.12 via `aws-cdk-lib`. `opentelemetry-api` stays pinned by `aws-opentelemetry-distro` (#1761)

### 📦 Dependencies

- Infrastructure: `aws-cdk` 2.1128.0 → 2.1146.1 (reads cloud-assembly schema 55; a global `cdk` older than this fails to deploy), `aws-cdk-lib` 2.265.0 → 2.274.0 (#1771, #1761)
- Backend: `strands-agents-evals` 1.7.0 added to the `dev` extra; `rich` 14.3.3 → 15.0.0 (#1796)
- TUI: `textual` 8.2.8, `httpx-sse`, `keyring`, `platformdirs` (#1788)

### 🏗️ Infrastructure

- ALB security group rules come from an `AwsCustomResource` that resolves the CloudFront origin-facing prefix list at deploy time (about 55 of the 60-rule quota) (#1746)
- New alarm `{prefix}-app-api-event-loop-lag`; ALB target group and container health-check intervals 30 s → 10 s, unhealthy threshold 3 → 2 (#1795)
- Shipped defaults synthesize 441/500 resources (was 436); every opt-in flag on, 454/500 (was 449)
- `platform.yml` forwards `CDK_SESSION_REWIND_ENABLED`, `CDK_SESSION_FORK_ENABLED` and `CDK_ALB_RESTRICT_TO_CLOUDFRONT`. The Runtime copies of the two session flags are written only while on

### 🔧 CI/CD

- **New release gate: every new feature flag must be named in the release notes, and every SPA flag on in prod but off by default must be accounted for in the newest entry.** `scripts/release/check-new-feature-flags.mjs` and `.github/workflows/new-feature-flags.yml` diff `feature_flags.py` and `feature-flags.ts` against `main` and compare `environment.production.ts` with `environment.ts` on every PR into `main`, like the backfill gate. The release skill gains a Feature flags table, a Still opt-in line and a Manual steps section; #1798 tracks each opt-in flag's promotion condition
- `release.yml`: `build-tui` job attaches the `aps_tui` wheel and `SHA256SUMS` to the release and appends an install section (#1788)
- Nightly pipeline seeds the eval user on the ephemeral stack and runs five families at k=1, non-blocking (#1794)
- Concurrent device-grant approval test made deterministic (#1778)

### 📚 Docs

- New specs: evaluation harness, conversation rewind and fork, CLI device authorization, TUI/web parity. Docs-site: Terminal Client page, "Load balancer ingress" on the platform page, exit-code guidance in troubleshooting. Kaizen research 2026-10-23 (#1782, #1768, #1770, #1792, #1746, #1795, #1757)

## [1.31.0] - 2026-10-24

Users can pin conversations, choose how long-term memory treats them (on, read only or off), and start incognito chats that use memory without adding to it. The sidebar marks conversations that are waiting on the user, and a paused turn that can no longer resume now answers in the conversation instead of failing with a 424. Stopped turns are now metered for what they actually used. Grouping the DynamoDB and Lambda alarms frees 45 resources under CloudFormation's 500-per-stack limit. Source provenance, structured extraction and the first half of agent handoffs land behind in-development flags (default off). Dependency updates resolve 201 of 202 open Dependabot alerts. One GSI (`PinnedSessionIndex`) is added to sessions-metadata. **The backend now needs Python 3.11 or later.**

### 🚀 Added

- **Pin conversations.** A Pin / Unpin item in the conversation menu, and dragging a row onto or off **Pinned**, moves conversations into a Pinned group at the top of the sidebar. Pins load on the first page of `GET /sessions` as `pinned` from a new sparse `PinnedSessionIndex`; `PUT` / `DELETE /sessions/{id}/pin`. Project conversations can't be pinned (409) (#1711, #1734)
- **Long-term memory mode: On, Read only or Off** on the `/memory` dashboard (`memoryMode` on `/users/me/settings`, missing = `on`). Read only keeps retrieval and writes every event with `extractionMode=SKIP`. Applies on every path that builds a session manager, including resume, MCP App dispatch and voice. The mode is part of the agent cache key. Agent and preview chats stay off (#1745, #1747, #1754)
- **Incognito chats.** A toggle beside the model picker on a new plain chat (shown only in memory mode On) starts a conversation that reads memory but saves nothing to it. The flag is stored when the session row is created and locked after that. The sidebar shows an incognito icon on these chats (#1756)
- **The sidebar marks conversations paused on the user** (OAuth consent, tool approval, `ask_user_question`, browser sign-in) with an amber dot, from a derived `awaitingInput` field on the session responses. It needs no new reads or writes (#1732)
- **Replace a knowledge-base file** in an Agent's knowledge base or a project's files. The new version uploads and processes while the old one keeps serving, and the old one is deleted once the new one is ready
- **Source provenance verification** (in development, default off: `SOURCE_PROVENANCE_ENABLED` / `CDK_SOURCE_PROVENANCE_ENABLED`, `features.sourceProvenance`). A `verify_sources` tool checks that a cited passage is in the document and that the asserted value appears in that passage. The result is shown under the answer as one of four states, and a plain page reference appears only when both checks pass. New `source_provenance` SSE event; verdicts are stored as `SRCV#` rows and replayed on `GET /messages` (#1682, #1690, #1696, #1699, #1700)
- **Structured extraction** (in development, default off: `DOCUMENT_EXTRACT_ENABLED` / `CDK_DOCUMENT_EXTRACT_ENABLED`, `features.documentExtract`). A `document_extract` tool runs a skill's field set over one or more documents as typed rows, and each value carries a provenance verdict. The typed schema goes on a side-channel `strict_tools` call and never into the turn's `toolConfig`. Needs `CDK_DOCUMENT_EXTRACT_MODEL_ID` set to a model with a catalog row; `CDK_DOCUMENT_EXTRACT_CONCURRENCY` is optional (#1691, #1692, #1693)
- **Agent handoffs, Phase 0 backend** (in development, default off: `HANDOFFS_ENABLED` / `CDK_HANDOFFS_ENABLED`). `HANDOFF#` rows, `POST /sessions/{id}/handoffs` and its get/dismiss routes, and `handoff_context` on the invocation path, which is accepted exactly once and keeps the source conversation's status current. No SPA yet (#1742, #1744)

### ✨ Improved

- **A paused turn that can't resume answers in the conversation.** A missing or expired snapshot or an unknown interrupt id used to return a 400, which the Runtime rewrote to a bare 424 ("Chat Request Failed"). It now streams a conversational `stream_error` (`error_kind: "resume_unavailable"`) and retires the dead prompt. Paused scheduled runs (`headless-` sessions) stay resumable for 7 days instead of 1 hour (#1731)
- **One MCP client per server, not per catalog entry.** Catalog rows that open the same connection (same URL, custom headers and auth mode) collapse to one, and their tool filters are merged, so two roles granting one server no longer fail the agent with a duplicate tool name. A disabled row never wins the dedupe (#1681, #1686)
- **An MCP App's action cards no longer multiply on reload.** One card per distinct call (session, frame, tool, arguments). Re-runs update it in place, and older rows are collapsed when read (#1664)
- The shared-conversation page sits on the app shell's background, like the conversation page (#1709)

### ⚠️ Changed

- **Backend `requires-python` is now `>=3.11`** (Pillow 13 dropped 3.10). Every runtime image is already on 3.12 or 3.13 (#1750)
- **Resume refusals return 200 with a streamed reply instead of HTTP 400.** API clients that resumed paused turns and matched on the 400 should read `stream_error.metadata.error_kind` instead (#1731)
- **DynamoDB throttle and Lambda error/throttle alarms are grouped.** 29 per-table and 25 per-function alarms (54 resources) become 9 metric-math alarms under new names. A notification names the group, and while one member keeps a group in ALARM, a second member failing sends no new notification. Anything subscribed to the old alarm names must be updated (#1708)

### 🐛 Fixed

- **A stopped turn is charged for what it consumed.** The cut call's row used to record zero output and no cache buckets. Usage is now estimated from the request it actually sent, using each model's own minimum cacheable prefix (4,096 tokens on Haiku 4.5). The partial reply also joins the live conversation, so the follow-up turn sees it (#1701, #1739, #1740, #1741)
- **Share editors can open and save the Agents shared with them.** Editors of PUBLIC and PRIVATE agents were shown a read-only form or refused, and a save that sent back owner-bound capabilities the editor lacks failed with 403 (#1679)
- **A knowledge-base upload whose browser `PUT` never landed fails cleanly** with "Please upload the file again." and releases its byte reservation, instead of dead-lettering the ingestion event. The nightly document reconciler applies the same check (#1676, #1677)
- **A saved default model applies to the next new chat** without a reload (#1585)
- **A deleted memory disappears from the `/memory` dashboard at once** instead of coming back from the reload's semantic retrieval
- **Quota admin cards render on load.** The quota writers emitted `+00:00Z` timestamps that made Angular's DatePipe throw; the writers are fixed and the SPA normalizes rows already stored (#1728)
- A DynamoDB table that throttled only reads, or only writes, could never raise its throttle alarm (`FILL(…, 0)` in the grouped alarm) (#1708)

### 🔒 Security

- **MCP App tool calls can no longer run on another user's MCP client.** `UIToolCatalog` was keyed by tool name alone, so in a shared process one user's App click could run with another user's credential. Entries are now keyed by `(owner, tool)` (#1455)
- **201 of 202 open Dependabot alerts resolved**, including all 22 critical. The one left is `opentelemetry-api` in `backend/uv.lock`, which stays pinned at 1.44.0 by `aws-opentelemetry-distro` (#1750, #1736, #1737, #1735)

### 📦 Dependencies

- Backend: `strands-agents` 1.57.2 → 1.61.1, `bedrock-agentcore` 1.24.0 → 1.24.2 (two local workarounds retired, and the local OpenAI cache-write recovery removed) (#1694, #1683); `pillow` 12.3.0 → 13.0.0 (uv override past `strands-agents-tools`' `<13` cap), `aiohttp` 3.14.3 → 3.14.4, `yarl` 1.23.0 → 1.25.1, `certifi` → 2026.10.19, `black` 26.3.1 → 26.10.1 (#1750, #1736)
- Frontend: `katex` 0.16.45 → 0.18.2, `vite` override → 8.1.6, `dompurify` override → 3.4.17, `vitest` / `@vitest/coverage-v8` 4.1.11 → 4.1.12 (#1737, #1750)
- Infrastructure: `js-yaml` 4.3.2 override for `@istanbuljs/load-nyc-config`, which drops `sprintf-js` from the dev tree (#1735)
- Other: scheduled-runs Lambda `opentelemetry-api/sdk` 1.44.0 → 1.45.1; docs-site `astro` 7.3.3 / `vite` 8.1.6; `certifi` and `black` in tui and scripts (#1750)

### 🏗️ Infrastructure

- `PinnedSessionIndex` (GSI6, sparse) on the sessions-metadata table. It is the only GSI change in this release (#1711)
- 54 per-resource DynamoDB and Lambda alarms become 9 grouped alarms. All flags on now synthesizes 449/500 resources (was 494) (#1708)
- `platform-ceilings.test.ts`: one synth-time guard for the 500-resource stack limit and IAM's 6,144-character managed-policy limit, checked against the all-flags-on synth and calibrated to dev's live stack (#1680, #1685, #1688)
- `platform.yml` forwards `CDK_HANDOFFS_ENABLED`, `CDK_SOURCE_PROVENANCE_ENABLED`, `CDK_DOCUMENT_EXTRACT_ENABLED`, `CDK_DOCUMENT_EXTRACT_MODEL_ID` and `CDK_DOCUMENT_EXTRACT_CONCURRENCY`. Each Runtime variable is written only while on (or set), so the defaults use none of the V2 environment budget

### 🔧 CI/CD

- Fixed date- and race-dependent backend tests that failed every PR (`test_attachment_index` eviction, `test_kb_dual_read`), a fake catalog that broke on develop after #1455, and Windows-only test failures (#1704, #1695, #1707)
- Smoke harness: a `source_provenance` row, with the event allowed in the frame contract's tail (#1690)

### 📚 Docs

- New specs: structured extraction, field-set authoring and source provenance. Also a one-pager on the research-admin content gap, prod's V1 Runtime GB-hours baseline and its first V2 days, an account MCP server scoping doc, and kaizen queue cleanup (#1687, #1689, #1697, #1702, #1703, #1705, #1706, #1684, #1454, #1448, #1678, #1698, #1730)

## [1.30.0] - 2026-10-18

Fixes to how an Agent (assistant) chat builds its context, raised by an instructor whose course assistants answered worse than the legacy system did. An assistant chat no longer reads or writes the user's long-term memory. Retrieved excerpts reach the model whole, and the model is told they are partial. An Agent that binds no tools or skills now runs with none instead of the viewer's own. The Runtime can now read assistant knowledge-base uploads, so spreadsheet analysis works in cloud. Eight finished features now default on, and full-context mode for small knowledge bases is added (in development, default off). **Deploy `backend.yml` before `platform.yml`** (see the release notes).

### 🚀 Added

- **Full-context mode for small assistant knowledge bases** (in development, default off: `ASSISTANT_KB_FULL_CONTEXT_ENABLED` / `CDK_ASSISTANT_KB_FULL_CONTEXT_ENABLED`, AgentCore Runtime only). When every `complete` document has a text layer and together they fit `ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS` (default 50,000), their full text goes at the end of the system prompt as one byte-stable `<knowledge_base>` block, and retrieval runs only for citations. On any error, an ineligible file type, more than 16 MB of raw files or text over budget, the turn retrieves as before. New prelude stage `agent_build.kb_full_context` (#1667)

### ✨ Improved

- **Eight finished features now default on.** Each was opt-in while in development and has run in production since 1.28.0. They are now feature switches: on unless a deployment sets the variable to `false`. Backend readers treat unset or empty as on, CDK defaults to on, and the local SPA build (`environment.ts`) offers them. The eight are Shared Projects (`CDK_PROJECTS_ENABLED`, `features.projects`), direct user grants (`CDK_USER_GRANTS_ENABLED`, `features.userGrants`), client turn timing (`CDK_CLIENT_TURN_TIMING_ENABLED`, `features.clientTurnTiming`), skill authoring tools (`CDK_SKILL_AUTHORING_ENABLED`; still inert until a role is granted `my_skill_create`), Word tracked changes (`CDK_WORD_TRACKED_CHANGES_ENABLED`), large document attachments (`CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED`, `features.largeDocumentAttachments`), folder attachments (`CDK_FOLDER_ATTACHMENTS_ENABLED`, `features.folderAttachments`) and folder sync (`CDK_FOLDER_SYNC_ENABLED`, `features.folderSync`). This also fixes a mismatch: since 1.28.0 the production SPA build has offered these features while their backend defaults were off, so a deployment that built it without setting the variables saw UI whose APIs 404'd. Session prewarm, the conversation index and the attachments KB stay opt-in (#1674)

### ⚠️ Changed

- **A deployment that never set the eight variables above gains those features on its next platform deploy.** Set any you don't want to `false` in the GitHub environment before deploying. Large document attachments adds about 11 resources (the prepare queue, its dead-letter queue, the Lambda and what wires them together). After the first platform deploy that creates them, re-run Backend Deploy's "Deploy large-document-prepare Lambda image" job so the Lambda runs the real image instead of the bootstrap stub (#1674)
- **Folder attachments' CDK default follows large document attachments.** Setting `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=false` turns folder attachments off with it instead of failing synth. Setting `CDK_FOLDER_ATTACHMENTS_ENABLED=true` explicitly without large document attachments still fails synth (#1674)
- **The AgentCore Runtime now carries `SKILL_AUTHORING_ENABLED`, `WORD_TRACKED_CHANGES_ENABLED` and `FOLDER_ATTACHMENTS_ENABLED` only while they are off** (as `false`), where it used to carry them only while on. An environment that had all three on drops three variables from the Runtime's environment. Deploy the backend first: the previous image reads an unset variable as off (#1674)
- **An Agent that binds no tools runs with none of the viewer's tools.** It used to fall through to the viewer's tool picker, so its toolset changed with whoever was chatting. System tools, admin always-on tools and attachment auto-enable still apply. A knowledge base with a complete CSV/XLSX now auto-enables the spreadsheet tools for such an Agent (RBAC-gated). The composer's tool picker is locked in every Agent conversation. Existing unbound Agents pay one `toolConfig` cache rewrite on their next turn (#1669)
- **An Agent that binds no skills runs with none of the viewer's skills**, and `/` commands activate nothing on it. Bound Agents, project harnesses and plain chats are unchanged. The skill picker and `/` menu are locked in every Agent conversation (#1671)

### 🐛 Fixed

- **Long-term memory no longer leaks between assistants.** Assistant turns built with `long_term_memory=False` retrieve no `<user_context>`, and every event they write carries `extractionMode="SKIP"` (through a per-manager client proxy, so plain chats on the shared client are unaffected). Records already extracted from past assistant chats stay in users' memory, but they no longer reach assistant chats (#1667)
- **Retrieved excerpts reach the model whole.** The legacy (S3 Vectors) context cap rises from 2,000 to 22,000 characters, which fits five full-size chunks. The excerpt preamble now says the excerpts are partial and that an ambiguous question should get a clarifying question (`RETRIEVED_EXCERPTS_PREAMBLE`). Earlier turns keep their persisted bytes (#1667)
- **`analyze_spreadsheet` can read assistant knowledge-base files in cloud.** The Runtime role had no read on the rag-documents bucket, so the tool listed a KB spreadsheet and then failed with AccessDenied (#1668)
- **`analyze_spreadsheet` finds a file whose stored name has leading or trailing spaces.** `list_spreadsheets` showed the name with the space, the model passed it trimmed, and the lookup said "not found". `_find_file` now strips both sides in its exact and same-stem passes (#1673)

### 🏗️ Infrastructure

- `AssistantDocumentsRead` (`s3:GetObject` on `rag-documents/assistants/*`) added as a statement on the existing `RuntimeMemoryStatsPolicy` managed policy. No new resource. `platform.yml` forwards `CDK_ASSISTANT_KB_FULL_CONTEXT_ENABLED` (#1668, #1667)
- CDK defaults for the eight promoted flags flip to on; the Runtime's env shrinks by three variables where they are on (#1674)

## [1.29.0] - 2026-10-17

MCP Apps work reliably against GitHub's App tools, browser sign-in moves into a docked panel shown at 1:1, and admins can send static custom headers to an external MCP server. Also fixes the 1.28.2 prod backend build that failed on ECR Public's anonymous pull limit. No infrastructure change.

### 🚀 Added

- **Custom headers on external MCP connectors**: an `mcp_external` server's config gains an optional `customHeaders` map (up to 10), sent on every request and on **Discover from server**, edited as key/value rows on the admin tool form. For server options that live in a header, such as GitHub's `X-MCP-Toolsets: issues,context`. Names the transport or auth owns (`Authorization`, `Cookie`, `Host`, `Mcp-Session-Id`, `X-Amz-*`, …), case-insensitive duplicates and non-ASCII or CR/LF values are refused; values are stored and shown in plain text, so a secret still belongs in the Secret ARN. A header change rebuilds the server's client (#1655)
- **Browser cards**: a `browse_web` run shows a framed page card under its tool rail (title, host · status, thumbnail of the latest screenshot, Open in a new tab), derived from the tool results with no new SSE event. The card carries the page across rails, so a screenshot taken after the agent writes text still reaches it; only `http(s)` URLs render (#1654, #1650)

### ✨ Improved

- **Browser sign-in opens in a docked panel**: the sign-in prompt is now a card that opens the live viewer in a right-docked `BrowserPanelComponent` on the shared docked-pane rail, replacing the inline viewer and its full-screen overlay. The panel owns URL minting and the origin-checked frame handshake, and releases the rail when the prompt resolves or the window lapses (#1654)
- **The sign-in page is shown at 1:1**: `request_user_login` resizes the remote Chrome window to 768 wide and to the height the SPA's panel gives the frame (`browser_frame_height` on each chat request, clamped 600–1000, default 832) before disabling automation, then restores the agent's 1280x800 on handback. The panel widens the rail when the window leaves room, never draws past 1:1, and offers Expand. Rollout switch `BROWSER_TAKEOVER_FIT_ENABLED` (default on). Adds nothing to the prompt (#1654)
- **The project crumb links straight to the project overview** instead of opening a two-item menu; what the project fixes (model, tools, skills) moves into the link's accessible name and title. Agent crumbs keep their menu (#1647)

### 🐛 Fixed

- **An MCP App form waiting for Submit no longer shows as failed.** GitHub's App write tools (`issue_write`, the PR writes) return `isError` on purpose while their form waits. `McpAppAwaitingSubmissionHook` marks the result `awaiting_user_submission`, and the frame header, response strip, tool rail and summary show "Waiting for you" (#1662)
- **An App's model context reaches the next turn.** `ui/update-model-context` was stored on a throwaway agent, so after GitHub's App created an issue the next turn said it had not. Pending context now lives in a bounded per-conversation store keyed by `(session, user)` and is prepended to the next user message, after the cached prefix (#1660)
- **An App-initiated `tools/call` reuses the conversation's live agent** instead of building one per press (a full agent build plus an AgentCore Memory restore, then discarded) (#1661)
- **A cached agent's dead MCP session reconnects on the next tool call.** A non-2xx POST from the server (e.g. GitHub answering 503) ended the shared session, and every cached agent holding it failed each call until eviction. `MCPSessionHealHook` restarts it before the call, a call whose session ended under it is reported as an unknown outcome so the model doesn't retry a write, and a Strands 1.57.2 hang on a cancelled call during session death is bounded at 3 s. Nothing before the first token; ~1–2 µs per MCP tool call (#1659)
- **An App call whose connection dropped is reported as "may have completed"**, not as success, and the shared client is reset so the next press and the next agent build reconnect (#1657)
- **App-initiated tool calls get tagged MCP content** (`{"type": "text", …}` plus `structuredContent`), so GitHub's issue pickers (labels, assignees, milestones) fill in (#1656)
- **A refused App tool call says why and is logged**: a tool missing from the UI catalog and one whose visibility excludes `app` now get distinct messages, and App call failures no longer stack one error toast per call (#1658)

### 🔧 CI/CD

- **Base images pull from ECR Public as an authenticated client.** The 1.28.2 prod Backend Deploy failed "Build app-api image" on ECR Public's anonymous data limit (`429 Too Many Requests`), leaving prod app-api on 1.28.1. `scripts/build/ecr-public-login.sh` logs Docker in before every backend image build and before the CDK deploy; the build retries once on a registry 429. Best-effort: without `ecr-public:GetAuthorizationToken` and `sts:GetServiceBearerToken` it warns and pulls anonymously as before (#1652)

## [1.28.2] - 2026-10-17

Fixes found in the first day of Shared Projects in production: tools, project memory, and sign-in. Also adds one opt-in admin setting. No infrastructure change, so this ships with `backend.yml` and `frontend-deploy.yml` only.

### 🐛 Fixed

- **One bad tool no longer takes chat down.** Two enabled MCP servers that expose the same tool name made Strands refuse to build the agent, so every conversation of every user with both turned on failed. Now the first source to claim a name keeps it, a later server loses only its clashing tools (through a per-agent `NameExcludingToolProvider`; the shared client is untouched), each skip is logged, and the model gets a sorted, byte-stable note naming what was left out (`tool_name_conflicts.py`) (#1643)
- **Platform tools win a name clash over MCP servers.** Built-in and context-bound tools claim their names before any server, so a server's `whoami` can no longer displace the platform's. `toolConfig` keeps its original order (#1644)
- **`disabled` tools never load.** A tool set to `disabled` kept loading for anyone whose toggle, Agent binding or admin pin still named it. `disabled` is now the runtime off switch (`freshness.drop_disabled_tools`, before the agent cache key and in the voice route); `deprecated` still loads for existing users (`docs/specs/mcp-server-retirement.md` §7a) (#1643)
- **Failed tool-call headings name the right integration.** A failed GitHub call was headed "Couldn't reach Canvas". `AgentStatusHook` records each call's integration, a batch where every call failed gets a deterministic "Couldn't use <name>" heading with no model call, and the summarizer may no longer name a system no call carries (#1643)
- **OAuth-gated MCP tools no longer vanish without a word.** When a member hasn't connected an OAuth provider, the model is now told which servers are waiting on a connection and not to invent their tools (a sorted note that changes only when `toolConfig` does). After the user connects, a cache hit re-checks the vault and rebuilds the agent with the tools, in the same conversation; still unconnected re-emits `oauth_required`. A parallel pre-flight race that dropped a sibling server sharing a provider is fixed. Adds about 200 ms only to cache hits on an agent that dropped a server for missing consent (#1639)
- **A project memory save no longer returns 500 when CountTokens drops the connection.** botocore's connection errors carry `response=None`, so the estimate fallback in `count_file_tokens` raised `AttributeError`. Any failure now falls back to the chars/4 estimate as documented (#1640)
- **Project memory files can be renamed.** `memory_save(replaces=old)` renames a file in one manifest swap, keeps anchors, pins, provenance and history, re-keys `FILEVER` rows, leaves the old name as an alias, and rewrites its `MEMORY.md` line. Refused when the new name is taken, the old file wasn't read or has changed since, or the save comes from a scheduled run. `memory_save`'s spec grows by about 126 tokens (#1641)
- **An invented memory anchor gets an error that says what to do.** A trailing `<!-- e:… -->` that isn't a system id is now `malformed_anchor` and the message says to remove it, instead of a `misplaced_anchor` message that sent the model in circles (#1641)
- **A redline of a file with a space in its name saves on the first try.** `redline_word_document` defaulted its output to `<source>-redline` and then refused that name under its own rule (letters, digits, `_` and inner hyphens), so the default failed for most real Drive file names and the tool rail showed a failed call before the model retried. The default is now folded to ASCII, with each run of other characters as one hyphen (`Q3 Budget (draft)` → `Q3-Budget-draft-redline`); a name the model passes is still validated as given (`_default_redline_name`)
- **Admin-added sign-in providers survive Platform Stack deploys.** A deploy that changes any property of the BFF app client resets its `SupportedIdentityProviders` to the template's, dropping providers added in Admin → Auth Providers. app-api now restores every enabled provider at startup and every 60 s (add-only, `app_client_reconciler`), and its own client writes preserve every `UpdateUserPoolClient` field instead of 12 (#1645)

### ✨ Improved

- **Hide the Cognito sign-in option.** A system admin can hide **Sign in with Cognito** from the sign-in page with a switch in Admin → Auth Providers. Visible by default; refused (422) while no other provider is enabled, and it reappears on its own if every provider is later disabled. `/auth/login?local=1` always shows it. One `SYSTEM_SETTINGS#login-page` item in the auth-providers table; `GET /auth/providers` gains `cognito_login_visible` (#1642)

### ⚠️ Changed

- **An MCP server's admin "Available Tools" list is now an allowlist.** It used to set only per-tool approval and always-on flags, and a whole-server toggle loaded every tool the server had. Now a non-empty list caps what the model is offered; an empty list still means "discover at runtime" (#1643). Tools a server marks for its MCP App only (`_meta.ui` hiding them from the model) pass the list and per-tool selections, so an App keeps the tools it calls itself, such as the Google Tasks board's `board_snapshot` refresh; they still never reach the model, so `toolConfig` is unchanged (`mcp_apps.hidden_from_model`) (#1649)

## [1.28.1] - 2026-10-16

Fixes the Platform Stack deploy that 1.28.0's feature launch rolled back.

### 🐛 Fixed

- **The platform dashboard no longer fails the deploy past 100 alarms.** CloudWatch rejects an alarm-status widget that lists more than 100 alarms, and the rejection rolls back the whole stack update. With every 1.28.0 feature on, prod's alarm count crossed 100, and the Platform Stack deploy rolled back on `PlatformDashboard` (`/widgets/7/properties/alarms: Should NOT have more than 100 items`). The "All platform alarms" row is now one full-width widget per 100 alarms (`alarmStatusWidgets`, `MAX_ALARMS_PER_STATUS_WIDGET`), so it grows with the count. No alarm, threshold or route changes.

## [1.28.0] - 2026-10-15

**Shared Projects launches**, with large document attachments (up to 50 MB, read on demand, searchable through the attachments KB) and Google Drive folder attachments with folder sync. Every feature this release carries turns on in the production SPA build, and for this deployment in its `production` GitHub environment. Projects arrives complete: roles, shared files from uploads, the web or Drive, governed project memory, schedules that deliver runs and publish Outputs, pinned skill versions, a page per setting, and the launch fixes for memory, sharing and refusals. Beside it, more changes reach every deployment:
- **Switching models continues the conversation**, with a cost warning, instead of starting a new one.
- **The composer's `+` menu** attaches files from Google Drive and holds skills, tools and connectors.
- **Keyboard shortcuts.**
- **One rule for model access** across chat, the catalog and api-converse, with denials streamed as a message.
- **Agents no longer bind Memory Spaces**, since memory now belongs to Projects.

The **AgentCore Runtime stops receiving 26 derived resource names**, which makes Runtime V2 selectable, and this deployment switches to it (`CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION=V2`, as dev has run since 2026-10-10). For an upgrade from 1.27.0, that means **`backend.yml` runs before `platform.yml`** (the pipeline enforces it). Word tracked changes, skill authoring, direct user grants, session prewarm and client TTFT turn on here as well. For other deployments they remain in-development flags, off by default.

### 🚀 Added

- **Keyboard shortcuts**: ⌘⇧O / Ctrl+Shift+O starts a new conversation, ⇧Esc focuses the message box, ⌘⇧S / Ctrl+Shift+S toggles the sidebar, ⌘⇧C / Ctrl+Shift+C copies the last response, and ⌘/ / Ctrl+/ opens a shortcuts sheet (also in the user menu). One table (`components/shortcuts/shortcuts.ts`) drives the handlers, the tooltips and `aria-keyshortcuts`, and ⌘K search moved into it. Shortcuts are inert while a dialog is open. ⇧Esc in the composer no longer stops a streaming reply; plain Esc still does (#1626)
- **`modelSwitched` on cost rows**: a call that ran on a different model than the one before it is flagged `modelSwitched`, beside `agentSwitched`. Now that a model switch continues the conversation in place, its first call re-writes the whole prefix with unchanged fingerprints and classifies `miss_avoidable`. The spend stays in `wastedUsd`, and the flag says it was explained. The admin cost anatomy (`GET /admin/costs/sessions/{id}/calls`) gains `modelSwitchMissCount` / `modelSwitchUsd` and the page names "N from a model switch". The PromptCache EMF namespace gains `ModelSwitchMiss`. Both are disjoint from the agent-switch pair, so a miss with both flags counts once, as an agent switch, and unexplained waste is `AvoidableMiss − AgentSwitchMiss − ModelSwitchMiss` (#1629)
- **Synthetic TTFT probe (configured, off until set)**: an hourly one-off Fargate task on app-api's task definition (`python -m apis.app_api.telemetry.ttft_probe`) sends a cold first turn, a follow-up and a prewarmed first turn as a dedicated user, records `TtftProbe*Ms` / `TtftProbeRuns` / `TtftProbeFailures`, then soft-deletes its conversations. `ttft-probe-not-reporting` alarms after 3 hours without a complete run. Set `CDK_TTFT_PROBE_USER_ID` (and optionally `CDK_TTFT_PROBE_MODEL_ID`) to turn it on; without it the schedule is disabled and no alarm exists (#1547)
- **Direct user grants (in development, behind `USER_GRANTS_ENABLED` / `features.userGrants`)**: a system admin can grant tools, models and skills to one user on top of their roles, with an optional expiry and note, from a **Direct access** card on `/admin/users/{userId}`. The API is `/admin/user-grants` under a new non-delegable scope, `admin.user_grants`, audited as `user_grant.updated` / `user_grant.deleted`. Grants are unioned into `UserEffectivePermissions` on each permission-cache fill, so every existing gate honors them; rows live in the app-roles table under `USER#<id>`. The flag gates only the admin write surface: a grant that exists still applies with it off (#1537, #1538)
- **Session prewarm (in development, behind `SESSION_PREWARM_ENABLED` / `features.sessionPrewarm`)**: the SPA starts a conversation's Runtime session before the send (a new conversation on page load, an existing one on the composer's first keystroke) through `POST /chat/prewarm`, which answers 202, dedupes per conversation for 10 minutes and caps a user at 10 a minute. That hides the ~1.5–2 s session start. The Runtime's `warm` invocation returns before any ownership read, lease, quota or model call (#1543)
- **User-perceived time to first token (in development, behind `CLIENT_TURN_TIMING_ENABLED` / `features.clientTurnTiming`)**: the SPA reports send-to-first-delta once per turn, after the token arrives, to `POST /telemetry/turn-timing`, which writes `ClientFirstTokenMs` and its first-turn/follow-up and warmed/cold splits to `AgentCoreStack/TurnLatency`. The turn-latency dashboard gains a client row (#1546)
- **Shared Projects: web content, Drive import and sync schedules in project Files (in development, behind `PROJECTS_ENABLED`)**: editors can add a web page or a bounded crawl, import from a connected file source such as Google Drive, and schedule syncs with **Sync now** and **Reconnect**, through a new `/projects/{id}/knowledge/sync-policies` proxy onto the harness's own sync-policy handlers. A sync re-fetches with the credentials of the editor who set it (#1571)
- **Folder sync (in development, behind `FOLDER_SYNC_ENABLED` / `features.folderSync`)**: a project saved from a Drive folder can be kept in step with that folder (`docs/specs/assistant-kb-sync.md` §11, `docs/specs/composer-project-folder-picker.md` §5.3, PR-4). KB sync gains a third source type, `drive_folder`: **one** policy per folder, whatever its file count, on the existing dispatcher and worker, so it counts once against the 10-schedules-per-agent cap. Its `sourceRef` is `{connectorId}:{folderId}`, and it keeps the folder's path for display. Each run checks the folder still exists (a 404 is a not-found strike, a trashed folder a grace skip), re-lists it with the folder-attachment walk and caps (moved into a shared `file_sources/folder_walk.py`), and applies the KB-sync gates per file: the listing's Drive version, then a sha256 of the bytes. A changed file is staged over its document's own S3 key; a new one is downloaded first and only then created as a document with provenance and staged; a file no longer in the folder is marked `removedFromSource` and kept, only when the walk saw the whole folder. The copies Save as project imported are adopted on the first run without downloading them again. A file someone deletes from the project is remembered on the policy (`excludedFileIds`) and never imported again. Runs are capped at 50 downloads, 250 MB and 12 minutes (`KB_SYNC_FOLDER_*`), and work past a cap waits for the next run; one file's failure is counted in the run's summary (`lastRunSummary`, counts only) and never fails the run. Every KB sync safeguard applies unchanged (interval enum, backoff and breaker, inactivity pause, reauth pause and resume). While the flag is off, app-api refuses a folder schedule and the dispatcher re-arms a due one without running it. With the SPA flag on, **Save as project** offers **Keep in sync with the folder** (off by default, Daily/Weekly/Monthly), and the project's Files page lists **Synced folders** with the usual schedule control, the last run in words, "Kept in sync with …" on the folder's files and "No longer in the folder" on ones it lost. A `drive_file` schedule on a file a folder already covers is refused (409). No new AWS resources; the kb-sync image gains `apis/shared/files/` (files, not dependencies). **A Platform deploy** carries `CDK_FOLDER_SYNC_ENABLED` to app-api and both kb-sync Lambdas; then a Backend deploy
- **Save a folder as a project**: a sent message's Drive folder chip gains **Save as project** (`docs/specs/composer-project-folder-picker.md` §5, PR-3). A dialog names the project after the folder, says how many files it will add, and says the project keeps a copy. Saving creates a project the caller owns and imports the folder's files into its Files with the caller's Drive connection, in batches of 50; a toast offers **Open project** while the person stays in the conversation. If some files cannot be imported after the project exists, the dialog says how many and why and offers to open it. Shown only while both `features.projects` and `features.folderAttachments` are on. No backend change: it runs over `POST /projects` and the project's existing import route. Keeping a saved project in step with its folder needs a folder-level KB sync source, proposed in §5.3; per-file sync policies cannot cover a folder.
- **Recent folders in "Project or folder"**: the picker beneath a new conversation's composer now lists the Drive folders the user attached before, newest first, one per folder, with its path underneath (`docs/specs/composer-project-folder-picker.md`, PR-2). They filter with the projects, by name or path; picking one attaches that folder afresh to the new conversation, exactly as **Attach this folder** would. A folder is offered only through a file source the user can still see, and never one already on the message. New app-api route `GET /folders/recent?limit=` (default 8, at most 20, behind `FOLDER_ATTACHMENTS_ENABLED`): one key query on the caller's own folder rows, projecting only what the picker shows, deduplicated by connector and folder id, and bounded at 100 rows read. Nothing on the turn path or in the prompt; no new infrastructure.
- **"Project or folder" beneath a new conversation's composer**: a picker modelled on Claude's desktop app scopes the work before the first message (`docs/specs/composer-project-folder-picker.md`, PR-1). It lists the caller's active Shared Projects, filtered as they type; picking one binds the new conversation to the project (`?project=` on the URL, resolved to the project's harness Agent; see the Changed entry), so the draft and staged attachments stay and the first turn stamps `preferences.projectId` as the project page does. **No project** clears the choice and **New project** creates one and binds to it. **Add folder from {source}** opens the `+` menu's Drive browser with **Attach this folder**, and the folder lands on the composer as PR-C's card. The popover is an APG combobox (filter keeps focus, arrow keys move the active option, Enter picks, Escape returns to the trigger). It shows only in the conversation page's empty state, never in a thread or an embedded preview, and each half rides its feature's flag: projects behind `features.projects`, folders behind `features.folderAttachments` with room left on the message. No backend change, nothing on the turn path or in the prompt. Recent folders (PR-2) and Save as project (PR-3) follow.
- **Folder attachments, Refresh (in development, behind `FOLDER_ATTACHMENTS_ENABLED` / `features.folderAttachments`)**: a folder attached to a conversation can be brought up to date (`docs/specs/drive-folder-attachments.md` §4.6, §4.9). The folder chip on a sent message offers **Refresh**: app-api re-lists the folder in the background (`POST /sessions/{id}/folders/{folderAttachId}/refresh`) and the folder comes back onto the composer as a card ("Checking for changes…", then "6 files · 1 updated, 2 new" or "up to date"), so the next message carries a manifest of the folder as it is now; the earlier message is never rewritten. Change detection is the KB-sync rule: Drive's `version` against the one recorded when the file was attached, then a sha256 of the bytes, so a comment or rename downloads once and changes nothing. A changed file is written to its **same upload id and S3 key** (new `FileUploadService.replace_file_content`): its thumbnail, `_derived/` sidecars and digest go, the quota moves by the size difference, and a reference document is prepared again (and re-indexed under its same attachments-KB id). A new file is imported with the expansion's caps; a file no longer in the folder keeps its row and is marked `removedFromSource` (the manifest line ends "removed from Google Drive"), but only when the walk saw the whole folder. A folder file the user deletes elsewhere (the Files page, a card) is now marked `removed` in its folder, drops out of the manifest, and neither resume nor refresh brings it back. A folder card whose Google Drive token lapsed offers **Connect**, which runs the consent popup and resumes. `GET /sessions/{id}/folders` lists a conversation's folders (the chip rebuilt from history finds its folder id there). Files attached before this change carry no version or hash, so their first refresh re-downloads them once. Each refresh records a content-free `FolderRefresh` metric. No infrastructure or environment change (drive-folder PR-D)
- **Folder attachments, the app (in development, behind `features.folderAttachments`)**: a user can attach a whole Google Drive folder to a message (`docs/specs/drive-folder-attachments.md` §4.7). Inside a folder, the composer's **Add from Google Drive** browser now offers **Attach this folder** beside **Attach** (not from search results, and not while files are ticked). The folder becomes one card in the composer that shows app-api's expansion as it happens ("Adding 3 of 6…", then "6 files" or "4 of 6 files · 2 skipped", with the reasons in a tooltip), polling the folder every few seconds until it settles and resuming a walk the server reports stale. **Remove** deletes the folder and the files it attached; **Try again** re-runs a walk that stopped short. A folder counts as one of the message's five attachments and a message takes at most two. Sending does not wait for the expansion: the model is told what is attached so far. Folders ride queued follow-ups (which are then never injected mid-turn) and drafts, and a restored folder's row is re-read so one deleted elsewhere disappears. The request carries `folder_attachment_ids`; the sent message shows a folder chip (name, file count, source) that expands to the files, rebuilt after a reload from the manifest already in the stored message, so the backend needed no change for that (the manifest's format is now a contract both sides' tests pin). Only the conversation page offers folders: the agent preview and the marketplace test drive, which would drop them, do not. On in `environment.development.ts` (the dev backend already has `FOLDER_ATTACHMENTS_ENABLED`), off locally and in production (drive-folder PR-C)
- **Large document attachments: semantic search (in development, behind `ATTACHMENT_KB_ENABLED` / `features.attachmentKb`)**: `document_read` gains a `query` argument that searches a conversation's large documents through the attachments knowledge base, or just one of them with `upload_id`. It returns up to 5 excerpts (2,000 characters each) with their PDF page numbers and tells the model to read those pages with `page_range` before answering. The note attached to a large document now names search first ("first with `query` … or `pattern`") when the turn's tool has it; told "first with `pattern`", the model never opened with search and paged through scanned pages as images instead. A document that is not indexed yet, was evicted, is over the per-user cap or failed comes back as its status and a suggestion to use `pattern`, not an error, and so does a failing knowledge base. Searches are scoped to the caller **and** the conversation: only `apis/shared/files/attachment_search.py` may retrieve from the knowledge base (an architecture test enforces it), it builds the `user_id` + `session_id` filter itself, and it drops any hit whose document id, attributes or file row do not name the caller and the conversation. The argument exists only on a deployment with the knowledge base, so `document_read`'s tool spec changes once when an environment turns it on and is byte-identical while it is off; `Retrieve` runs only when the model asks, never before the first token. Each search records `DocumentRead` with `mode=query` and `hit_count`. In the SPA, a large document's chip on the composer and message cards follows its index (*Indexing…*, then *Searchable*), polled from a new `GET /files/{id}/search-status` (one row read, no Bedrock call) every 10 to 30 seconds while indexing, for at most 30 minutes, once per upload. A document is searchable as soon as its text is indexed (Bedrock's `TEXT_INDEXED`, about 80 s for a 500-page PDF on dev, recorded on the row as `kbIndex.textIndexedAt`), not only once image extraction finishes (about 11 minutes there); until then a search notes that its images and scanned pages are still being indexed. **Turning it on takes a Platform deploy** with `CDK_ATTACHMENT_KB_ENABLED=true` (which now also sets the flag on the AgentCore Runtime, only while on) and an SPA build with `features.attachmentKb` (`docs/specs/large-document-attachments.md` §4F, §4G, §5 PR-4)
- **Folder attachments, the turn path (in development, behind `FOLDER_ATTACHMENTS_ENABLED`)**: a chat turn can name attached Drive folders (`folder_attachment_ids`, beside `file_upload_ids`), and the model gets a manifest of each folder instead of its bytes (`docs/specs/drive-folder-attachments.md` §4.4). Nothing is user-visible yet: no UI sends the field (the SPA's folder card is a later change). With the flag on, the Runtime takes at most two folders per message, each counted as **one** attachment against the 5-file limit after the files, and reads each folder's row with one DynamoDB `GetItem` in a worker thread, overlapping the uploads' S3 reads; a turn without folders reads nothing new. A row from another conversation or one the user removed is skipped. The user message gains one `<folder name=… source=… status=… files=…>` block per folder, listing each attached file's path in the folder, `upload_id`, size and type, up to `FOLDER_MANIFEST_MAX_ENTRIES` (50, about 1,500 tokens) and then a count of the rest, followed by one line telling the model to read documents with `document_read` (`pattern`, then `page_range`) and, where those tools are on, spreadsheets and decks with theirs. A folder still being added lists what is attached so far. The block is written once into the persisted user message, a pure function of the row as read on that turn, so history stays byte-stable and later turns pay nothing for it. A folder holding a document injects `document_read` on that turn and a folder holding a spreadsheet turns on the Spreadsheet Analysis tools, classified from the row exactly as an upload is; the tool specs are unchanged. `document_read`'s listing gives each folder file a `path` (`folder name/path inside it`). Folder rows now record the connector's display name for the manifest's `source`. Each manifest records a content-free `FolderManifest` metric (status, entries listed, whether the list was cut, characters). **A Platform deploy** carries the flag to the Runtime, only while `CDK_FOLDER_ATTACHMENTS_ENABLED=true` (no bytes against its environment budget while off); then a Backend deploy (drive-folder PR-B)
- **Folder attachments, the backend (in development, behind `FOLDER_ATTACHMENTS_ENABLED` / `CDK_FOLDER_ATTACHMENTS_ENABLED`)**: the groundwork for attaching a Google Drive folder to a conversation as one attachment, with its files read on demand (`docs/specs/drive-folder-attachments.md`). Nothing is user-visible yet: no UI reads the new SPA flag (`features.folderAttachments`, off in every environment) and the manifest the model will plan from is a later change. With the flag on, app-api mounts `POST /sessions/{id}/folders` (body `connectorId`, `folderId`, `folderName`, `folderPath`), which resolves the connector exactly as the Drive browser does, creates a **folder row** in the user-files table (`FOLDER#` beside the session's `FILE#` rows) and starts an expansion task in the background; `GET …/{folderAttachId}` reports its status, counts and files, and says when an `expanding` row has gone quiet past `FOLDER_EXPANSION_TIMEOUT` (15 minutes) so a client can call `POST …/resume`, which re-runs the walk skipping files already attached; `DELETE` removes the row and every file it attached (S3, sidecars, thumbnail, quota and, through the bucket's delete event, the attachments-KB entry). The task walks the folder breadth-first through the connector, following subfolders and recording each file's path from the root, and imports every file that has an on-demand reader (pdf, docx, txt, md, html, csv, xls, xlsx, pptx) through the same path as a single Drive import, at most three at a time, with progress written to the row every five files. Images and unknown types are counted and never fetched. It stops listing at `FOLDER_ATTACH_MAX_FILES` (100) and attaching past `FOLDER_ATTACH_MAX_BYTES` (250 MB); one file's failure marks that file and continues; the first storage-quota refusal stops the task with the rest left for `resume`; a token the provider rejects ends the row `failed` with `needs_consent`. File rows gain `delivery` (`inline`, the default every existing row reads as, or `reference`): a document-class file imported from a folder is stored `reference` and is prepared and read through `document_read` whatever its size, including under 4 MB; spreadsheets and decks from a folder stay `inline` because their tools already read them on demand. A session's file listings now key on the `FILE#` prefix, and deleting a session deletes its folder rows too. Each expansion records one content-free `FolderAttachment` metric (files listed, attached, skipped by reason, bytes, wall time, truncated). **Turning it on takes a Platform deploy** with `CDK_FOLDER_ATTACHMENTS_ENABLED=true`, which requires `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=true` (synth refuses it otherwise, since a folder's files are read through the prepare Lambda's sidecars) and sets the flag on app-api only; no resources. Then a Backend deploy for the image (drive-folder PR-A)
- **The composer's `+` menu, and attaching files from Google Drive**: the `+` button beside the message box opens a menu instead of the device file picker alone. **Add files or photos** opens the picker as before. **Add from {connector}** appears once per connector an administrator has mapped to a file-source adapter (Google Drive today) and opens the same folder browser the knowledge base import uses, in a new attach mode: files whose type or size a conversation can't take are greyed out, a Google Doc, Sheet or Slides file is attached as the .docx, .xlsx or .pdf it exports to, and the pick is capped at the message's remaining file slots. Each chosen file gets its own card ("Adding from Google Drive…") while app-api fetches it with the user's vaulted token and stores it as an ordinary upload (`POST /files/import`: the device-upload type, size and quota rules, the digest or large-document preparation, one file per call so one failure is one card with Retry). A connector that isn't connected yet runs the usual consent popup inside the browser. Below the file rows the menu carries the three Customize tabs as submenus: **Skills** lists the skills turned on and writes the picked one into the message as its `/command`, **Tools** is a list of switches that stays open while several are flipped (locked where an Agent dictates the set, a tool is pinned, or a retiring tool is off), and **Connectors** is a list of switches too: on runs the connector's consent popup and off disconnects it, without leaving the composer; each ends in a Manage row. The Drive adapter now refuses a file over the largest upload cap before downloading it (from Drive's size, or mid-stream for an export of unknown size) and reports what a native document downloads as (`downloadMimeType` on browse entries). The sent message now shows a card for an attachment the composer held as metadata (one imported from a file source, or one restored from a draft after leaving and returning), which previously sent fine but drew no card. No new flag: the menu's source rows exist only where an administrator has mapped a file source, and the rest reads lists the app already loads. No infrastructure or environment change (`docs/specs/composer-add-menu.md`)
- **Large document attachments: the attachments knowledge base (in development, behind `CDK_ATTACHMENT_KB_ENABLED`)**: each prepared large document is indexed into one shared managed knowledge base per environment (reserved id `attachments`), by the S3 location of its original, so the managed parser's OCR and layout extraction are available to the semantic search a later change adds to `document_read`. Nothing is user-visible yet. The large-document queue and Lambda carry it: a preparation that ends ready ingests the original (document id `att#{user}#{session}#{upload}`, attributes `user_id`, `session_id`, `upload_id`), a delayed check polls until it is indexed, an S3 Object Deleted event removes it, and a daily reconcile removes orphans, settles statuses and evicts documents whose conversation has had no turn for 30 days (`ATTACHMENT_KB_RETENTION_DAYS`). Opening a conversation re-queues its evicted documents. Each user may have 500 MB of indexed attachments (`ATTACHMENT_KB_PER_USER_MAX_BYTES`), accounted per document in the assistants table under `AST#attachments`; past that a document is `skipped_cap` and still readable through `document_read`. Row field `kbIndex` records the state. The knowledge base is created on first ingest. **Turning it on takes a Platform deploy** with `CDK_ATTACHMENT_KB_ENABLED=true` (which requires `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=true`): two EventBridge rules, the user-files bucket's EventBridge delivery, and grants on the large-document Lambda and the managed-KB service role (read `user-files/*`). While it is on, the large-document event source drops to 2 concurrent and the function's timeout rises from 5 to 10 minutes, because the first ingest in an environment provisions the knowledge base. Then a Backend deploy for the image (`docs/specs/large-document-attachments.md` §4E′, §5 PR-3)
- **Large document attachments, the turn path (in development, behind `LARGE_DOCUMENT_ATTACHMENTS_ENABLED` / `features.largeDocumentAttachments`)**: a user can attach a pdf, docx, txt, md or html file up to 50 MB (instead of 4 MB). With the backend flag on, presign and the upload's completion check admit a document-class file up to `LARGE_DOCUMENT_MAX_BYTES`; the SPA flag raises the composer's limit to match, names the real ceiling when a file is over it, and marks such a file "Large document, read on demand". On the turn, the file resolver reads each upload's row first and returns a reference-class file without fetching it, so a 50 MB attachment adds no S3 read or base64 before the first token. The file reaches the model as text in the user message: its stored digest with the `document_read` handle once preparation is ready, otherwise a fixed `<document-reference … status="preparing"/>` stub, plus a note telling the model to call `document_read` with the file's `upload_id`, finding pages with `pattern` and reading them with `page_range` (worded as an instruction because Haiku 4.5 otherwise answers that it sees no file). It counts toward the 5-file limit but not the inline byte budget, injects `document_read`, and keeps its card after a reload. The text is written once into the persisted message and never rewritten, so restored history stays byte-stable. A large PDF's card thumbnail is rendered from its first page shard rather than the original. Each reference records a content-free `AttachmentReference` metric (size bucket, format, status). Bytes sent directly in a request body still get the oversized note. The Runtime needs no variable. Turn it on with the GitHub variable `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=true` (a Platform deploy, see the preparation entry) and an SPA build with the flag on (`docs/specs/large-document-attachments.md` §5 PR-2)
- **Large document attachments, preparation (in development, behind `LARGE_DOCUMENT_ATTACHMENTS_ENABLED`)**: the groundwork for attaching a pdf, docx, txt, md or html file over the 4 MB inline limit (up to 50 MB) by reference. Nothing is user-visible yet: the upload limit is unchanged, so no file is in the new class (`is_reference_document`). When one completes upload, app-api marks it `preparation: pending` and sends it to a new prepare queue instead of building its digest in-process. A new `large-document-prepare` Lambda (arm64 image, 1,024 MB) writes a text layer (`_derived/text.jsonl`) and, for a PDF, 10-page shards (`_derived/pages-0001-0010.pdf`, …) beside the original, builds the digest from the text it already extracted, and marks the row `ready`; a document it cannot read is marked `failed`. `document_read` then reads a prepared document from those sidecars, fetching only the shards a page range needs, with the same output and caps; the tool spec is unchanged. Deleting a file or a session also deletes its `_derived/` objects. **Turning it on takes a Platform deploy** with `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=true`, which adds the queue, its dead-letter queue, the Lambda, two alarms and app-api's flag and queue URL (11 resources; none while off), then a Backend deploy for the image (`docs/specs/large-document-attachments.md` §5 PR-1)
- **Word tracked changes (in development, behind `WORD_TRACKED_CHANGES_ENABLED`)**: the agent can read a contract's redline and write one. **Reading:** a `.docx` with tracked changes reaches the model with each change written out as `[deleted: …]` / `[inserted: …]` and its comments inline, as a chat attachment, through `document_read` and the upload digest, and through `read_word_document`. Before this, Bedrock's parser merged both sides of an attached redline ("State of IdahoDelaware", measured on dev), `document_read` dropped deletions and showed insertions as settled text, and `read_word_document` lost both sides. A document without tracked changes reads exactly as before. **Writing:** `redline_word_document` takes a list of `{find, replace?, comment?, occurrence?}` edits and saves a new copy of the document with real Word tracked changes and comments, authored as the signed-in user (or a given `author`). Only the words that differ are marked, matching ignores curly quotes, dash variants and spacing, and the call is all or nothing: a miss, an ambiguous match, an overlap, or a match that would cut into existing tracked changes, a hyperlink or a field saves nothing and names each problem. It edits the package directly (stdlib, no Code Interpreter) and rewrites only the paragraphs it changes. It joins the Word tools for users who have them, adding about 500 `toolConfig` tokens a turn while the flag is on. Turning it on takes a **Platform deploy** with `CDK_WORD_TRACKED_CHANGES_ENABLED=true`, which sets the flag on both app-api and the Runtime (`docs/specs/word-tracked-changes.md`)
- **Skill Creator, a platform skill that helps users write their own skills**: interviews the user, drafts a description that gets the skill used and lean instructions with reference files, saves it, and walks them through trying and refining it. With the Skill Authoring tool (`my_skill_create`, behind `SKILL_AUTHORING_ENABLED`) it saves and edits through the approval card. Without it, it hands the user a draft to add under Customize → Skills → Add. It is adapted from Anthropic's Apache-2.0 `skill-creator` without the evaluation harness, which needs subagents and script execution this platform doesn't have; the bundle carries its own `NOTICE.md` and license. The bootstrap seed creates it as the admin-catalog skill `skill_creator` and grants it to **no role**: grant it to a pilot role under Admin → Roles. Re-run `bootstrap-data-seeding.yml` to add it; an existing row is left alone, and a user's own skill holding the id is never overwritten. The seed also now quotes a `SKILL.md` description that contains `: `, which previously produced invalid frontmatter (skill-creator PR-C, `docs/specs/skill-creator.md`)
- **Skill authoring tools (in development, behind `SKILL_AUTHORING_ENABLED`)**: seven agent tools that author the invoking user's **own** skills from a conversation: `my_skill_list`, `my_skill_read` (fields, instructions and the file list, no file bodies), `my_skill_read_file`, `my_skill_create`, `my_skill_update`, `my_skill_write_file` (text files only) and `my_skill_delete_file`. There is no whole-skill delete. One catalog tool, `my_skill_create` (seeded `enabledByDefault: false`, not public), provisions all seven; they also need `SKILLS_ENABLED` on. Every write pauses on the existing approval card, which shows what will be written and, for an edit, which of the user's shared agents and projects run the skill unpinned and will pick up the change (pinned bindings are listed as unaffected). A decline cancels the call. `my_skill_create` tells the user to turn the new skill on under Customize → Skills and start a new conversation; `my_skill_update` says earlier activations in the conversation are stale. The specs add 1,303 tokens to `toolConfig` for a user who has the tool, and the family is agent-cache eligible. **A Platform deploy is needed before the tools can write:** the AgentCore Runtime role gains `s3:PutObject` and `s3:DeleteObject` on the skill-resources bucket's `skills/` prefix, and `CDK_SKILL_AUTHORING_ENABLED=true` sets the Runtime flag. Re-run the bootstrap seed to add the catalog row (skill-creator PR-B, `docs/specs/skill-creator.md`)
- **Shared Projects: skill versions (in development, behind `PROJECTS_ENABLED`)**: a skill added to a project is pinned to its content as of that save, so its author's later edits don't change what the project runs until an editor updates it. The rail's **Tools & skills** row is split into **Tools** and **Skills**, each its own dialog on the shared tool selector. **Skills** shows each skill's version and date, says when a newer version is available, and **Update** (`POST /projects/{id}/skills/{skill_id}/pin`) moves the pin; each pin change is a settings version. A version (`SKILL#{id}` / `VERSION#{n}` in the skill catalog table) is cut only when something pins, and it is reused while the skill is unchanged. Its reference files are copied to content-addressed keys (`skill-versions/{id}/{sha256}`), so re-uploading a file never changes a pinned version. Disabling or deleting the skill still stops it running, and a hard delete removes its versions. The pin is `config.version` on the binding, checked by `validate_agent_write` on any agent. Bindings made before this keep running the latest version until pinned. No infrastructure or environment change (Shared Projects 3.1, `docs/specs/shared-projects.md` §7)
- **Shared Projects: schedules in a project (in development, behind `PROJECTS_ENABLED`)**: an editor or the owner can schedule a prompt to run in a project (`/projects/{id}/schedules`, needs `SCHEDULED_RUNS_ENABLED` too). It runs on the project's assistant with its tools, as the person who made it, on their own headless grant, so only they can change or resume it. Every member sees the project's schedules and each one's recent runs (`…/{scheduleId}/runs`, kept 90 days), without the creator's task. An editor or the owner can pause or delete anyone's, and the creator is told. A schedule runs only while the project is active and its creator is still an editor or the owner. Removing, demoting or the person leaving pauses their schedules at once, and so does archiving (restoring resumes them). The dispatcher checks the same rule before every run and pauses one that fails it. A pause tells the creator and the owner (new inbox kind `project_schedule_paused`), and deleting a project deletes its schedules. In a person's own `/schedules`, a project schedule shows its `projectId`, can be paused or deleted there, and is changed or resumed from the project (409 otherwise). Audit actions `project.schedule_created`, `_updated`, `_paused`, `_resumed` and `_deleted`. **A Platform deploy is needed before the Backend deploy:** the scheduled-runs dispatcher and worker gain read/write on the projects table and the `DYNAMODB_PROJECTS_TABLE_NAME` and `PROJECTS_ENABLED` variables, and their image gains `apis/shared/notifications/` (Shared Projects 3.2a, `docs/specs/shared-projects.md` §7)
- **Shared Projects: a schedule can deliver each run to its project (in development, behind `PROJECTS_ENABLED`)**: a project schedule with `deliverTo: "project"` shares each completed run with the project as its creator, exactly as the Share dialog would (the conversation with its tool summaries and artifacts), noted "Scheduled: <label>" under *Shared with the project*, where members open it and the project's assistant can read past runs. `notifyMembers` sends the usual shared-task notice. A schedule keeps its newest 10 deliveries shared (`PROJECTS_SCHEDULE_RUNS_KEPT`) and unshares older ones; a run's row in its history links the share while it lasts. In a scheduled run, saves to the project's shared memory become proposals for an editor (`proposerKind: "schedule"`) and the shared index can't be rewritten; the tool specs are unchanged. Share writing moved to `apis/shared/shares/writer.py`, used by app-api's shares and the worker alike. **A Platform deploy is needed before the Backend deploy:** the scheduled-runs worker gains read-only AgentCore Memory access, write on the shared-conversations table and its bucket's `shares/*`, read on the artifacts table and write on the audit table, and its image now installs `strands-agents==1.57.2` and its direct dependencies (Shared Projects 3.2b, `docs/specs/shared-projects.md` §7)
- **Shared Projects: the Schedules UI (in development, behind `PROJECTS_ENABLED`)**: the project rail gains a **Schedules** row ("2 schedules · 1 paused", "None", or "Not turned on" where `SCHEDULED_RUNS_ENABLED` is off) that opens a dialog listing every schedule in the project: its cadence, who made it, its state with the reason it stopped (worded as the bell words it), its next and last run, and "Shared with the project" when it delivers. Edit and Resume follow the schedule's `canEdit`, Pause and Delete its `canManage`; Delete confirms first, and a refused resume shows the server's reason on the schedule. Each schedule's **Run history** expands from `…/runs`, linking a delivered run to `/shared/{shareId}`. Viewers see it all read-only. **New schedule** and **Edit** open the schedule form in a project mode (`/schedules/new?projectId=…`, `/schedules/{id}/edit?projectId=…`): no agent or tool picker, a "Share each run with the project" choice and "Notify members when a run is shared" (only while sharing), saves through the project's routes (an edit sends only the fields that changed), and returns to the project with the dialog open. Run now there runs once on the project's assistant as the caller's own task. The legacy `/projects/{id}/schedules` link opens the dialog, and so does the bell's `project_schedule_paused` notice (a deleted schedule opens the project). A delivered run is tagged **Scheduled** under *Shared with the project* (the shared-task response gains `scheduleId`), Activity words the `project.schedule_*` actions and a schedule's deliveries, and on the personal `/schedules` page a project schedule carries its project's name and **Manage in project** instead of Edit and Resume. No infrastructure or environment change (Shared Projects 3.2c, `docs/specs/shared-projects.md` §7)
- **Shared Projects: a schedule can publish its runs' artifacts to Outputs (in development, behind `PROJECTS_ENABLED`)**: a project schedule that shares its runs can also set `publishOutputs` ("Publish its artifacts to Outputs" on the form; the API refuses it without `deliverTo: "project"`, and stopping sharing turns it off). After each delivered run, the scheduled-runs worker shares every artifact the run made with "Project members" as the creator, exactly as the artifact Share dialog does (both share rows and the project's `OUTPUT#` pointer, rolled back if the pointer fails), and unshares the schedule's previous run's outputs, so Outputs hold the latest edition. Only shares carrying the schedule's id are unshared, never one the creator made by hand, and a run that makes no artifact leaves the last edition. Each output is `project.output_shared` with `reason: "schedule"`. Outputs tag a schedule's output **Scheduled** (`scheduleId` on the outputs list), the Schedules dialog says when a schedule publishes, and Activity words it. The artifact-share row writes, their delete and the Outputs pointer rebuild moved to `apis/shared/shares/artifact_shares.py`, used by app-api and the worker alike. **A Platform deploy is needed before the Backend deploy:** the scheduled-runs worker's grant on the artifacts table goes from read to read/write (Shared Projects 3.2d, `docs/specs/shared-projects.md` §7)

### ✨ Improved

- **One tool selector everywhere**: the admin role form's four grant lists (inheritance, tools, admin scopes, models), the Agent form, the Schedule form and project bindings all use one `<app-tool-selector>` with search, category chips, Selected only, select-all and clear. Locked non-delegable scopes read "System admins only", retiring and disabled models are badges rather than blocks, and ids no longer in a catalog survive a save. Request shapes are unchanged (#1528, #1529)
- **Composer refinements**: the empty-state composer matches the in-thread one (a flat shell with no drop shadow, the model picker beneath the shell in both layouts), and the model selector's effort label rises from 2.6:1 to 4.63:1 contrast, passing WCAG AA (#1611, #1619)

### ⚡ Performance

- **Runtime warm-up finishes before `/ping`**, so a V2 snapshot (taken at the first healthy ping) includes it; about one in five restored sessions used to redo it on the first turn (1.7–3.4 s prelude instead of ~1 s). `warm_before_ready()` runs in the lifespan on a worker thread bounded at 60 s. On V1 a fresh container becomes ready about 0.7 s later; pre-booted pool containers are unaffected (#1542)

### ⚠️ Changed

- ⚠️ **The production SPA build turns on every in-development feature switch** (`environment.production.ts`: `projects`, `largeDocumentAttachments`, `folderAttachments`, `attachmentKb`, `folderSync`, `userGrants`, `sessionPrewarm`, `clientTurnTiming`). The backend flags still default off. A deployment that builds the production SPA without setting the matching `CDK_*_ENABLED` variables to `true` will offer those features with an API that returns 404; set the variables or turn the `features` entries off before building. With large documents and the attachments KB on, the stack gains 13 resources (the prepare pipeline's 11, plus the attachments KB's two rules)
- ⚠️ **The AgentCore Runtime no longer receives 26 resource-name variables; the inference-api derives them from `PROJECT_PREFIX` and a new `AWS_ACCOUNT_ID`.** The Runtime's environment goes from about 2,600–3,000 bytes to about 1,200–1,400, under the V2 Runtime's 2,560-byte limit, and from 45–49 variables to 20–24, so `CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION=V2` becomes selectable. The names are the ones CDK has always built with `getResourceName`, and a CDK test holds the two in step; both services log `… derived environment …: N set, M matched, K drifted` at startup. **A deployment that has renamed any of these resources** must keep sending that variable through a CDK override, or the Runtime will address a table or bucket that does not exist. A CDK deploy updates the Runtime definition in place. **Upgrading from 1.27.0, run `backend.yml` before `platform.yml`**: `scripts/platform/check-runtime-env-contract.sh` stops the Platform deploy, changing nothing, while an older inference-api image is live (`docs/specs/agentcore-runtime-v2.md` §7.6, §8) (#1533, #1535)
- ⚠️ **Agents can no longer bind a Memory Space.** Memory belongs to Projects now. The `memory_space` binding kind, the bound-space `memory_list` / `memory_read` / `memory_write` tools, the bound-space prompt injection and `unavailableMemory` on the `agent_notice` event are removed. Stored bindings are ignored, not migrated (the next form save drops one), so an agent bound to a space loses its memory tools and injected context on deploy, and a write naming `kind: "memory_space"` is a 400. Project memory and `/memory/spaces` are unchanged (#1621)
- **One rule decides model access everywhere.** Chat, the `/models` catalog and `set_default_model` now share `grants_model_access` (`apis/shared/rbac/model_access.py`). A catalog row with `enabled: false` is refused for everyone on chat and api-converse, `*` holders included; a role grant allows; a row's legacy `availableToRoles` allows, now on chat too. The check runs before the session row, the title task or attachments are touched, so a refused first turn leaves no phantom conversation, and the denial streams as an unsaved conversational message naming the model and the cause instead of a 403 that the data plane turned into a 424 (#1525, #1530, #1532, #1539)
- **A knowledge base founded by a Drive import or web crawl starts managed** under `MANAGED_KB_NEW_DEFAULT`, as one founded by an upload already did; before, it was created classic and stayed classic. Crawled pages created while the KB provisions now wait rather than being failed by the stale sweep. Existing classic knowledge bases are unchanged. Project Files accept only a managed knowledge base and answer 503 otherwise (#1574)
- **Shared Projects: a project with no skills or no tools runs with none (in development, behind `PROJECTS_ENABLED`)**: a harness that binds no skills (or tools), or whose bound ones were all dropped for a member, no longer falls through to that member's personal picks, so the project's setup no longer changes with whoever is typing. Admin always-on tools still apply to a project that binds no tools (#1616, #1618)
- **Switching models continues the conversation instead of starting a new one.** Picking another model in an open conversation now keeps you in it, with its agent or project, and the next message runs on the new model. Because the prompt cache is per model, that message processes the whole conversation again, so the picker first asks **Switch model?** with the conversation's size and roughly what the switch adds. Changing **Effort** asks the same way, since it also misses the cache. The prompt appears only when it costs something: the conversation has messages, its cache is still warm (last reply within the cache's lifetime: 30 minutes for Responses-API models such as GPT-6 and Kimi K3, 5 minutes otherwise, matching the backend's `cache_ttl_seconds_for`), the current model caches, and the switch adds at least a cent. It is weighed against what the last message was sent with, not what the picker shows, so a change stacked on a switch picked but not yet sent, or a return to the model and effort the cache holds, goes through without asking. **Don't ask again** turns it off on that browser (`confirm-cache-reset` in `localStorage`). A conversation now restores its last model once, when it opens, so a later metadata refresh can't put the old model back. The **New chat** / **New session** / **New conversation** labels are gone from the menu. Switching back to a model whose own cached copy is still warm, at the same effort, doesn't ask: the guard keeps one entry per (model, effort) the conversation wrote, each timed from its last call (#1625, #1630, #1633)
- **`prompt-cache-avoidable-miss` alarms on unexplained misses only**: the alarm now watches `AvoidableMiss − AgentSwitchMiss − ModelSwitchMiss` (metric math, same alarm resource and threshold) instead of the raw `AvoidableMiss` sum. A model switch now continues the conversation in place, so explained re-writes are routine traffic and would page on users doing what the UI offered. `@`-mention misses, previously counted toward the alarm, are excluded too. `WastedUsd` and its alarm still carry every dollar (#1629)
- **Shared Projects: a project conversation names the project, not its agent (in development, behind `PROJECTS_ENABLED` / `features.projects`)**: a new conversation in a project no longer shows the project's hidden harness Agent as a launch card (or a card-shaped loading skeleton); it shows the usual greeting, and the composer's placeholder reads "Ask anything in {project}…", in the thread too. Project conversations now carry the project on the URL (`?project=<projectId>`) instead of the harness Agent (`?assistantId=<harnessAgentId>`): the composer's project picker, the project page's tasks and composer, the sidebar, search, a model switch, New task, and the redirect that fills in a bare `/s/:id` from `preferences.projectId`. A new `ConversationBindingService` resolves `?project=` to the harness from the project list, or one `GET /projects/{id}` for a direct link, and the turn still sends the harness as `assistant_id`, so the backend is unchanged. A message sent while the project is still resolving waits for it rather than starting a plain chat; one that cannot resolve is refused with a toast and the reason shown on the empty state. An older link with a harness in `assistantId` still opens the project and is rewritten to `?project=` (`docs/specs/composer-project-folder-picker.md` §3.4)
- **Shared Projects: Outputs show a preview of each artifact (in development, behind `PROJECTS_ENABLED`)**: each card on a project's Outputs is now a sheet showing the top of the artifact: Markdown as text, a CSV as a small table, a web page's text in a browser frame, an SVG as its image. On hover or focus the sheet lifts and its preview scrolls, and an output on its second version or later fans out the sheets behind it. The newest output a schedule published leads the section as a wide card with the schedule's cadence and next run. `GET /projects/{id}/outputs` gains `preview`, a bounded excerpt computed from the artifact's content on the first listing that finds none and kept on the `OUTPUT#` row, so later listings read no content. No infrastructure or environment change (Shared Projects 3.3, `docs/specs/shared-projects.md` §7)
- **Shared Projects: "tasks" are now "conversations" (in development, behind `PROJECTS_ENABLED`)**: everything people see in a project calls a conversation started there a *conversation*, the word the rest of the app uses, instead of a *task*: the composer ("New conversation in …"), Recents and Shared with the project, **Continue in my own conversation**, the share dialog, the model menu's **New conversation**, memory, settings, schedules, Activity, the bell, error messages and the user guide. The project's assistant says it too: its tools are renamed `shared_tasks_list` → `shared_conversations_list` and `shared_task_read` → `shared_conversation_read`, their results use a `conversations` key and a `<shared_conversation>` block, and the workspace guidance and `memory_save` description say "conversation". Changing those specs and the guidance re-writes each project harness's cached prefix once after the deploy. The API paths (`/projects/{id}/tasks`, `/shared-tasks`), the `SHARED_TASK#` rows, the `project.task_shared` / `task_unshared` audit actions and the `project_task_shared` notification kind keep their names, so no data changes. No infrastructure or environment change (`docs/specs/shared-projects.md` §2)
- **Shared Projects: each setting is a page (in development, behind `PROJECTS_ENABLED`)**: the project rail's rows now open pages instead of dialogs: `/projects/{id}/instructions`, `files`, `tools`, `skills`, `schedules`, `members`, `activity` and `history`, beside the existing `memory`, each under a `Projects / Name / Page` breadcrumb, so a link lands on the page and Back works. **Model** is a dropdown on its row that saves as soon as a model is picked. Instructions, Tools and Skills ask before you leave with unsaved changes, and Instructions saves on ⌘S / Ctrl+S. Activity's Version link opens that version in History. Old tab links still work (`/settings` opens Instructions; anything else opens the project). No API, infrastructure or environment change (`docs/specs/shared-projects.md` §6)

### 🐛 Fixed

- **Switching from an OpenAI model to Claude no longer replays unsigned reasoning.** GPT turns store their reasoning as `reasoningContent` blocks with no signature, and Claude checks the signature on every reasoning block it is sent. Claude models on Converse now see history through a per-call projection (`apis/shared/models/signed_reasoning.py`) that drops unsigned reasoning blocks, like the existing text-only projection. The shared history is never changed, and a Claude-only history has nothing to drop, so its cached prefix is unchanged
- **A project viewer can no longer make a project conversation public.** Sharing a conversation that belongs to a project with a public link, by creating the share or switching an existing one to public, now needs the project's owner or an editor; anyone else gets a 403. Viewers keep specific-people and project sharing, and the share dialog offers "Public link" only to an owner or editor. While Projects is switched off a project conversation cannot be made public at all, since the role cannot be checked.
- **A schedule with an unknown timezone is a 400, not a 500.** `ZoneInfoNotFoundError` is a `KeyError` and escaped the schedule routes' `ValueError` handling. The scheduled-prompts service now validates the zone on create and on edit (also for a paused schedule, which stores it unread until it resumes) and both the project and personal schedule routes answer 400.
- **A turn on an agent the caller cannot use no longer says whether it exists.** A deleted agent or project harness answered 404 and an inaccessible one 403. Both now stream the same conversational refusal (`stream_error`, `forbidden`).
- **The composer menu's switches tell screen readers the truth**: a Tools or Connectors switch in the composer's `+` menu flipped its own `aria-checked` on every click, while the row followed the real state, so a sign-in abandoned, a disconnect that failed or a tool save that failed left the row reading "Not connected" (or off) while announcing "checked". The switch is now controlled by that state alone (`MenuToggleItemDirective`). No backend, infrastructure or environment change
- **Connecting a connector from the composer no longer puts a consent card in the conversation**: switching a connector on in the `+` menu's Connectors submenu (and connecting from the Connectors page, a file-source browser, the export dialog, the knowledge base, a project's files or a tool's page) registered the sign-in as a pending conversation consent, so the open conversation drew an "authorize" card at its end until the sign-in finished, and kept it after a popup was closed unfinished. These sign-ins now go through `OAuthConsentService.startUserConsent`, which tracks the popup and its completion but never surfaces it as a conversation prompt; a turn paused on the same provider keeps its card, and that popup completes it. In the menu the row carries the progress: a placeholder skeleton while the connector list and each connection status load, "Awaiting consent" while the popup is open, back to off if it closes unfinished, a "Pop-up blocked" state with an **Open sign-in** row that reopens it from the click, and a "{Connector} connected." toast on success. No backend, infrastructure or environment change (`docs/specs/composer-add-menu.md`)
- **Markdown artifacts typeset math**: a Markdown artifact showed its LaTeX as source (`$z = \frac{\bar{x} - \mu_0}{\sigma / \sqrt{n}}$`, `$$t = …$$`) where the chat typesets it. The Markdown render wrapper now renders math with KaTeX 0.16.45, the chat's version, loaded from jsDelivr with SRI, using the chat's delimiters: `$$…$$`, `\[…\]`, `\(…\)`, the AMS display environments, and `$…$` only where it cannot be currency, so "a $5 fee" and "from $1M to $2M" stay prose. If KaTeX's stylesheet cannot load, math falls back to the browser's native MathML rendering. **New versions only:** the wrapper is baked into each immutable version, so an artifact written before this keeps showing raw LaTeX until the agent writes a new version; the render Lambda does not re-render old ones. **A Platform deploy is needed** for KaTeX's stylesheet and fonts: the artifact origin's CSP (the CloudFront response-headers policy and the render Lambda) adds `https://cdn.jsdelivr.net` to `style-src` and `font-src`, a host `script-src` already allowed. Until it lands, new Markdown artifacts with math render through the MathML fallback
- **A weekly schedule ran the day after the one it showed.** The backend stores a schedule's `weekday` as 0=Monday..6=Sunday (`compute_next_run_at`), but the schedule form's day picker and every cadence summary counted from Sunday, so picking Monday saved 1 and the schedule ran on Tuesday while the personal `/schedules` page, a project's Schedules page and a scheduled output's card in Outputs said Monday. The SPA now uses the backend's convention in one place (`WEEKDAY_LABELS` in `schedules/schedule-wording.ts`), and the weekly default is Monday (0). **Stored schedules are not migrated:** each keeps running on the day it always ran, and its label now names that day, so a weekly schedule made in the UI before this fix will read one day later than the day its creator picked (picked Monday, now shows Tuesday). Anyone who wants the original day back can edit the schedule and pick it again. No API, infrastructure or environment change
- **A project's Activity linked artifact and memory-file versions to settings History.** An output or memory entry whose audit record carries the artifact's or file's `version` showed a "Version n" link to Settings › History, which holds only settings versions, so it opened the wrong version or none. Only instruction, model, tool and skill saves link there now (found validating Shared Projects 3.2d on dev, `docs/specs/shared-projects.md` §7)
- **A resumed turn is archived under its own key, and an archive write never replaces another turn's object.** The conversation archive placed a turn from the index of its last assistant message, so a turn that resumed after a pause and ended on a tool result, with no assistant text after it, was written over the previous turn's object (seen on dev with `ask_user_question`). The runtime now places the turn by counting the messages its request appended. A new turn's put is create-only, and a resumed turn reads its paused copy first and replaces it only if it is the same turn. A turn cut short by Stop or a dropped connection is now archived too, with the partial answer the user saw. A CDK deploy grants the AgentCore Runtime role `s3:GetObject` on the archive's `conversations/` prefix; until then a resumed turn keeps its paused copy (#1380, `docs/specs/conversation-search.md` §4)
- **Voice and dictation start in Chrome**: mono capture is now `ideal` rather than `exact`, an `AudioContext` that rejects the requested sample rate falls back to the device's own, and the error toast names the browser's error. A mono-incapable microphone no longer wipes the saved microphone choice (#1524)
- **A send the Runtime refuses no longer looks delivered.** A Runtime 403 "Unauthorized inbound token" (transient, not tied to token age) is retried once, with a refreshed token when one is available; the 403 comes from the data plane, so a retry cannot run a turn twice. A send that fails before the stream opens shows **Not sent** with the reason and **Retry** on the bubble (#1526, #1536)
- **A knowledge-base migration verifies every document in Bedrock before promoting.** A classic → managed migration could promote an agent while documents were missing or failed in the new KB. Each document's status is now checked (`GetKnowledgeBaseDocuments`): a missing one is re-sent (at most 3 times), a failed or ignored one fails the migration with the files named and the agent stays on classic, and the upgrade card shows the specific reason instead of "Something went wrong" (#1579)
- **`document_read` pattern excerpts keep the match.** Each matching line was cut to its first 200 characters, so a match deep in a long Word paragraph came back without the matched text and the model usually answered "not stated". The excerpt is now cut around the match. On the harness's Word fixture accuracy went from 1/5 to 5/5 (#1593)
- **api-converse batch traffic no longer fires the `AvoidableMiss` alarm.** API-key requests share one pseudo-session, so unrelated requests read as cache misses of each other. api-converse rows now carry the prefix fingerprints and a pricing snapshot, a predecessor counts only when its whole prompt is a prefix of this one, and real misses on these rows are now priced in `wastedUsd` (was $0) (#1612)
- **Pages open at the top, and Back restores where you were.** A new page no longer opens already scrolled down; a revisited page, including by Back/Forward, restores its offset (`RouteScrollService`), and a conversation restores its scroll on Back, saved at `NavigationStart` because Angular removes the DOM before `ngOnDestroy` (#1586, #1589)
- **A docked artifact or file preview no longer squashes the next page.** Leaving a conversation with a pane docked open kept the right padding on non-chat pages until a refresh; the panels now release their claim on destroy, which also fixes the Agent Designer preview, the marketplace test drive and the shared view (#1590)
- **A new conversation picks up its server row after its first turn**, so "Project members" sharing and the sidebar's project grouping no longer need a reload. Every new conversation makes one `GET /sessions/{id}/metadata` after its first stream closes; nothing is added to the turn path (#1572)
- **Shared Projects: no `@`-mentions in a project conversation (in development, behind `PROJECTS_ENABLED`)**: a hand-off would have run without the project's setup and re-written the cached prefix, so the composer no longer offers or sends one (#1615)
- **Shared Projects: memory saves stay consistent (in development, behind `PROJECTS_ENABLED`)**: an update that changes a memory file's description rewrites its `MEMORY.md` index line, so new conversations stop answering from a stale index; `memory_save` requires `description` and is conditional on the content hash `memory_read` returned, so a save over a teammate's newer change, or over a file the conversation never read, is refused (409 on the REST path). The harness guidance tells the model to call `memory_save` before claiming a save (dev A/B: false "saved" claims 2/10 → 0/10) (#1622, #1624)

### 🔒 Security

- **An upload's stored size is checked before it completes.** The presigned PUT does not sign `Content-Length`, so a client could declare a small `size_bytes` and store more, past the size cap and quota. `POST /files/{id}/complete` now reads the stored size: over the cap is a 400, a size different from the declared one (or none) is a 409, and either way the upload is marked failed, its object deleted and quota untouched. The SPA always declares the real size (#1560)
- **Dependency security patches and log scrubbing**: `pyjwt`, `urllib3`, `werkzeug`, `multidict`, the Angular runtime and CLI, `sharp`, and overrides for `undici`, `hono`, `piscina`, `brace-expansion`, `proxy-addr`, `@modelcontextprotocol/sdk`, `source-map-js`, `fast-uri`, `ip-address` and `http-cache-semantics` (see Dependencies); user-controlled values in feedback, fine-tuning and project-memory log lines go through `scrub_log` (CodeQL log injection), as do the project-schedule and share-storage error logs; the artifact preview's tag stripping leaves no `<` behind (#1620, #1631, #1632)

### 📦 Dependencies

- Backend: `pyjwt` 2.13.0 → 2.15.0, `urllib3` 2.7.0 → 2.8.0; lockfile `werkzeug` 3.1.6 → 3.1.9, `multidict` 6.7.1 → 6.9.1 (#1620)
- Frontend: Angular runtime 21.2.20 → 21.2.25, `@angular/build` / `@angular/cli` 21.2.16 → 21.2.27, `sharp` 0.35.4 → 0.35.5, plus raised or new `overrides` (#1620)
- Scheduled-runs image: adds `strands-agents` 1.57.2 and its direct dependencies at the `uv.lock` pins (#1549)
- Markdown artifacts: KaTeX 0.16.45, loaded from jsDelivr with SRI (#1588)

### 🏗️ Infrastructure

- `RuntimeEnvironmentPayloadGuard` fails `cdk synth` when a V2 Runtime's environment would exceed 2,560 bytes (V1: a warning), replacing the 1.27.0 failure mode where the stack went `UPDATE_ROLLBACK_FAILED`; the payload test fails CI above 2,000 bytes (#1533, #1535)
- Runtime execution role: `s3:GetObject` on the conversation archive's `conversations/*` (#1521), and `s3:PutObject` / `s3:DeleteObject` on the skill-resources bucket's `skills/*` in every environment, flag or not (#1557)
- Scheduled-runs dispatcher and worker: read/write on the projects table, the worker also Memory `ListEvents` / `GetEvent`, the shared-conversations table and its bucket's `shares/*` (with a prefix-scoped `ListBucket`), read/write on artifacts and write on the audit log, with the matching env vars. These apply with Projects off (#1545, #1549, #1551, #1552)
- app-api always receives `WORD_TRACKED_CHANGES_ENABLED` and `LARGE_DOCUMENT_ATTACHMENTS_ENABLED` (`false` while off), so the next Platform deploy re-registers its task definition (#1570, #1573)
- One EventBridge rule for the TTFT probe, disabled until `CDK_TTFT_PROBE_USER_ID` is set (#1547)
- The artifacts CloudFront response-headers policy allows `https://cdn.jsdelivr.net` in `style-src` and `font-src`, for KaTeX (#1588)
- New opt-in GitHub variables, all unset by default: `CDK_USER_GRANTS_ENABLED`, `CDK_SESSION_PREWARM_ENABLED`, `CDK_CLIENT_TURN_TIMING_ENABLED`, `CDK_TTFT_PROBE_USER_ID`, `CDK_TTFT_PROBE_MODEL_ID`, `CDK_WORD_TRACKED_CHANGES_ENABLED`, `CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED`, `CDK_ATTACHMENT_KB_ENABLED`, `CDK_FOLDER_ATTACHMENTS_ENABLED`, `CDK_FOLDER_SYNC_ENABLED`, `CDK_SKILL_AUTHORING_ENABLED`, and `SKIP_RUNTIME_ENV_CONTRACT_CHECK` (#1537, #1543, #1546, #1547, #1570, #1573, #1580, #1592, #1610, #1557, #1535)

### 🔧 CI/CD

- The Python base images pull from ECR Public (`public.ecr.aws/docker/library/python:3.13-slim`, same digest) instead of Docker Hub, whose unauthenticated rate limit was failing Backend Deploy (#1534)
- `scripts/platform/deploy.sh` runs `check-runtime-env-contract.sh` before `cdk deploy`, reading the live inference-api image's contract label from ECR; `SKIP_RUNTIME_ENV_CONTRACT_CHECK` bypasses it for a deploy role without ECR read (#1535)
- `backend.yml` builds a `large-document-prepare` image in every environment (its first run creates the ECR repository; the deploy step skips while the feature is off), and the nightly Trivy scan covers it (#1573)
- `deploy-runtime-image-if-changed.sh` waits up to 20 minutes, up from 10, for the Runtime to reach READY, since a V2 update snapshots first (#1542)

## [1.27.0] - 2026-10-08

**Conversation search** arrives and is on by default: `Cmd/Ctrl+K` searches your own conversations by title and opening prompt, and, where a deployment turns on the opt-in conversation index, by anything said in them, jumping to the matching turn; the same dialog finds projects, agents and artifacts. **Conversations are kept for 365 days, up from 90**, with an archive that rescues conversations Memory has already let go. Two **security** fixes close a cross-user exposure on a shared session id and make voice take its identity only from the authenticated token. Hosted OpenAI models now **retry transient faults** instead of force-stopping, failed and interrupted turns are now **metered**, and app-api no longer stalls under `api-converse` bursts. Word redlines keep their tracked changes in knowledge bases, text-only models accept attachments, and every dialog gets an accessible name. **Shared Projects**, still off by default, completes its memory phase (governance, a Memory page, maintenance, content checks) and gains Outputs. **A CDK deploy is required, and two backfills run after it** (see the release notes).

### 🚀 Added

- **Conversation archive (opt-in, off by default)** — the write path full-text conversation search is built from. With `CDK_CONVERSATION_INDEX_ENABLED=true`, each finished turn's user and assistant text (tool calls and results excluded, 16 KB cap) is written to a new private, unversioned `{prefix}-conversation-archive` bucket in the background after the response completes, so it adds nothing before the first token. Forked shared conversations are archived under the forker. Deleting a conversation removes its archived turns whether or not the flag is on, and the bucket's lifecycle rule follows `CDK_CONVERSATION_RETENTION_DAYS`. A CDK deploy creates the bucket, and the backup and restore scripts include it. The conversation index and the messages route read it (#1380, #1463, #1466, `docs/specs/conversation-search.md` §4)
- **Conversation index consumer (opt-in, off by default)** — keeps a shared conversation-search knowledge base in step with the archive. The archive bucket now sends S3 events to EventBridge; two rules (turn written, turn deleted or expired) feed a new `{prefix}-conversation-index` SQS queue (with a `-dlq` that alarms when non-empty), drained in batches of 10 at a concurrency of 2 by a new `conversation-index` container Lambda. Each archived turn becomes one document (id `conv#{user_id}#{session_id}#{message_index}`) in a Managed Knowledge Base the consumer creates on its first write (`AST#conversations / KB#conversations` in the assistants table, tagged `purpose=conversation-search`); a deleted or expired turn's document is removed. Agent teardown and `cleanup_orphaned_agent_rows.py` refuse the reserved `conversations` id, whose record has no agent beside it by design. The rules are created disabled unless `CDK_CONVERSATION_INDEX_ENABLED=true`. A CDK deploy creates the queue, rules and function, and `backend.yml` gains `build-conversation-index` / `deploy-conversation-index-code` to replace its bootstrap stub. Conversation search reads the index for its full-text matches (#1380, #1467, #1483, `docs/specs/conversation-search.md` §4)
- **Conversation retention reconcilers** — two daily jobs that make `CDK_CONVERSATION_RETENTION_DAYS` hold everywhere. A new `conversation-index` reconciler Lambda (same image as the consumer, second handler) deletes archive objects past retention that the lifecycle rule has not reached yet, and search-index documents whose archived turn is gone, one 10-document call a second and at most 2,000 a run, so it never crowds the per-account document quotas that agent uploads share. It runs whatever `CDK_CONVERSATION_INDEX_ENABLED` says, because it is how documents left behind while the flag was off are cleaned up. A new scheduled ECS task runs app-api's own image to delete **sessions** whose last turn is past retention, through the same cleanup as a user's delete (Memory events and summaries, files, shares, artifact shares, archived turns), so they leave the sidebar instead of opening empty. It never deletes a session with a resumable turn or a pending interrupt, or one with no `lastMessageAt`, and it works oldest first, 500 a run, a second apart. **It deletes nothing until `CDK_CONVERSATION_RETENTION_PRUNE_ARMED=true`**, and even armed, the first run in an environment (and the first after the retention period changes) only reports the count and the oldest and newest last-message times. `CDK_CONVERSATION_RETENTION_PRUNES_SESSIONS=false` turns session pruning off entirely. A CDK deploy creates the Lambda, both schedules and the task's IAM, and `backend.yml`'s `deploy-conversation-index-code` deploys the reconciler image too. The two delete routes and the pruner now share one cascade, so a cleanup step added later reaches all three. The reconciler pages knowledge-base documents 100 at a time and skips documents already gone (#1380, #1471, #1473, `docs/specs/conversation-search.md` §3)
- **Conversation search (on by default)** — `Cmd/Ctrl+K` anywhere in the app, or the search button in the sidebar header (beside the collapse control; with the sidebar collapsed, beside the expand button) opens a search dialog over the user's own conversations. Before anything is typed it lists the eight most recent conversations and New conversation / New project / New agent. Typing filters loaded titles at once, then matches titles and opening prompts across every conversation (a new `GET /sessions/search` on app-api, `mode=lexical`, DynamoDB only); Enter or a pause adds full-text matches from the conversation index with a highlighted snippet (`mode=all`, at most 20 a minute per user, past which the dialog says it is showing title matches only). Choosing a result opens the conversation scrolled to the matching turn (`/s/{id}?m=msg-…`). Every result is the caller's own: the only code that queries the shared index builds the `user_id` filter from the session cookie, and each hit is joined back to the caller's own session row, so a deleted conversation or a lost filter shows nothing. Full-text matches need the conversation index (`CDK_CONVERSATION_INDEX_ENABLED`, opt-in); with it off, search matches titles and opening prompts only and makes no knowledge-base calls. Session rows gain `titleLower` and `firstPrompt` (written with the title). **With the upgrade, run `backend/scripts/backfill_session_search_attributes.py --apply`** (dry-run without `--apply`) against the sessions-metadata table: until it has run, conversations created before this release are found only by the titles already loaded in the sidebar. `CDK_CONVERSATION_SEARCH_ENABLED` (app-api) and `features.conversationSearch` (SPA) default on, as a permanent feature switch: set both to `false` together to opt out. A CDK deploy adds the variable and `CONVERSATION_RETENTION_DAYS` to app-api; nothing on the AgentCore Runtime changes (#1380, #1480, #1497, #1506, `docs/specs/conversation-search.md` §5–§7)
- **Conversation search: projects, agents and artifacts** — the search dialog gains scope chips (All · Conversations · Projects · Agents · Artifacts). In All, typing shows one section per scope that has matches, in that fixed order and capped at five rows, with a *Show all N* row that switches to the scope's full list; a query that matches nothing shows one *No matches* line, and a scope whose list failed to load says so without hiding the others. Projects match on name and description (only in builds with Projects on), agents on name and description (your own and shared ones, drafts included, plus the store agents you pinned, tagged *Public*), and artifacts on title (with their type and when they last changed). All three filter lists the app already reads, fetched at most once per page load (artifacts only once a query reaches them), so there are no new routes and no backend change. ←/→ at either end of the input change scope, the chips are a keyboard tablist, and a screen reader hears the count once a search settles ("12 conversations, 2 projects"). Same `features.conversationSearch` flag (#1380, #1491, `docs/specs/conversation-search.md` §6a)
- **`backend/scripts/prune_sessions_without_events.py`** — a one-off for the conversations that lost their messages to the old 90-day expiry before it was raised to 365. It deletes sessions older than 90 days whose AgentCore Memory events and archived turns are both verifiably gone, through the same cleanup as a user's delete and with the pruner's guards. It is dry-run by default (`--out` lists the candidates), stops if none of the five newest sessions shows Memory events, re-checks each session before deleting it, and supports `--user`, `--limit` and `--sleep`. It loads app-api's configuration from the deployed task definition (#1380, #1472, `docs/specs/conversation-search.md` §3)
- **`backend/scripts/backfill_conversation_archive.py`** — copies every live conversation (active or archived, forks included) whose AgentCore Memory events still exist into the conversation archive, one object per turn, byte-identical to what the runtime writes for the same history: the user's words from their `displayText` row or with injected long-term memory stripped, the project and agent each turn actually ran on, and the time the turn ended. The index consumer indexes each object as it lands. Dry-run by default (`--out` writes the per-session plan); `--apply` needs `--confirm-prefix` and refuses a deployment with `CONVERSATION_INDEX_ENABLED` off unless `--archive-without-index` is passed, which writes the archive as a rescue without indexing it (for a deployment that keeps the index off: the messages route reads the archive whatever the flag says, and objects written this way are not indexed later by themselves). Skips preview sessions, session ids AgentCore Memory cannot address (which can hold no events), sessions active in the last 15 minutes, and every turn already archived (the put is conditional, so it never overwrites a turn the runtime just wrote). Oldest sessions first, `--sleep` (default 0.2 s) after every read and write, plus `--user` and `--limit`. It loads app-api's configuration from the deployed task definition (#1380, #1475, #1479, #1481, `docs/specs/conversation-search.md` §7)
- **`backend/scripts/reindex_conversation_archive.py`** — re-queues every archived turn for the conversation index consumer, for a deployment that indexed turns before the document id carried the user (the id was `conv#{session_id}#{message_index}`; session ids are not unique across users, so two users could share a document). It sends one synthetic *Object Created* message per turn to the consumer's queue, at most ten a second, and changes nothing in the archive; the daily reconciler deletes the old-format documents. A deployment upgrading from 1.26.0 never indexed under the old id and does not need it. Dry-run by default; `--apply` needs `--confirm-prefix`; `--user` limits it to one owner (#1380, #1483, `docs/specs/conversation-search.md` §4)
- **A conversation whose messages expired from Memory now opens from the archive.** When AgentCore Memory returns no events for a session, `GET /sessions/{id}/messages` serves the session's archived turns instead: text only (tool calls, attachments and reasoning were never archived), at their original message ids so a search hit can still jump to its turn. A session with live events never reads the archive; a new, empty one pays one S3 listing. No IAM or configuration change: app-api already had read access to the bucket (#1380, #1475, `docs/specs/conversation-search.md` §4)
- **A conversation opened from the archive is read-only.** The agent cannot pick up a conversation Memory no longer holds, and a new turn there would overwrite its first archived turn, so the composer is replaced by a notice with a *Start a new conversation* button. `GET /sessions/{id}/messages` marks such a response `fromArchive: true`; the field is optional and absent on Memory-served responses, so older clients are unaffected (#1380, #1478, `docs/specs/conversation-search.md` §10 q4)
- **Customizable sidebar, and Schedules in the sidebar** — a new **More** row under the sidebar's navigation entries opens a menu of the entries the user has hidden, plus **Edit sidebar…**, a dialog to show or hide each entry (Agents, Projects, Artifacts, Customize, Schedules) and drag it into a new order (or move it with the arrow keys on its handle). Changes show in the sidebar as they are made and are saved to the user's account when the dialog closes, so the layout follows them across devices. *Reset to default* clears it. **Schedules** is new to the sidebar: the page was open to every user but reachable only by direct URL. It is shown by default; with `SCHEDULED_RUNS_ENABLED=false` the entry leads to the page's "not available" state. Stored as `sidebarItems` on `GET`/`PUT /users/me/settings`; the backend checks each entry's id format, uniqueness and count (at most 32), not a fixed list, so a new entry needs only a frontend change. No infrastructure change (#1509)
- **The share dialog names the skills that sharing an agent hands over.** Anyone an agent is shared with can run the skills its owner wrote and attached (invoke-through), and can get the model to show their instructions. Until now only the marketplace submit dialog said so. When the agent is public, or as soon as the first person is added, the share dialog now shows an amber callout naming each such skill. It reads the published snapshot recipients actually run, not the owner's draft. The list comes from a new owner-only `GET /agents/{id}/shares/exposed-skills` (403 for editors and viewers), which reads the same `exposed_skills` rule as the marketplace disclosure. No feature flag, and nothing on the turn path changes (#1435)
- **Shared conversation snapshots show the model's one-line tool summaries**, as the live session does, instead of only the plain "Ran …" lines. The snapshot body now stores `toolSummaries` at share time, and `GET /shared/{id}` returns them in the same shape as `GET /sessions/{id}/messages`. The view also reads the S3 body once instead of twice. Shares made before this change return no summaries, and nothing is backfilled. Re-sharing a conversation picks them up (#1443)
- **iOS companion app scaffold (`ios/`), not shipped or deployed.** A SwiftUI app and a local `AgentCoreKit` Swift package that build, launch in the simulator and run their unit tests. It has no sign-in, networking or chat yet. It sets Swift 6 strict concurrency with warnings as errors. `sync-version.sh` now writes the repo version into `ios/Config/Version.xcconfig`, and a path-gated `test-ios` CI job lints and tests it on GitHub's `xcode-27` runner. No deploy workflow builds, signs or distributes it, and nothing in a deployment changes (#1485)
- **Shared Projects: the project page is a composer with a settings rail (in development, behind `PROJECTS_ENABLED`)**: the six tabs are gone. The page is now a breadcrumb, a composer that starts a task, then **Recents** (the caller's tasks) and **Shared with the project**. Beside them is a rail with one row each for Instructions, Files, Model, Tools & skills, Members, Activity (editors) and History. Each row is a one-line summary that opens a dialog, read-only for viewers. Rename, archive or restore, delete and leave are in a menu on the project's name in the breadcrumb, and the owner's "editors can manage members" switch is in the Members dialog. Old `/projects/:id/:tab` links open the matching dialog once. The dialogs share a new `app-dialog-shell`, which names the CDK dialog container from its title, so axe's `aria-dialog-name` rule passes on them. No API change (#1461, #1493)
- **Shared Projects: telling teammates about shared work (in development, behind `PROJECTS_ENABLED`)**:
  - **Share notifications.** Sharing a task with the project can now notify members, with a note of up to 280 characters. `POST /conversations/{sid}/share` with `accessLevel: "project"` takes `notify` (`{all: true}` or `{emails: [...]}`) and `note`. Nobody is notified unless `notify` is sent, and the sharer never is. Naming someone who isn't a member returns a 400 that lists them, and no share is created. Either field on a share that isn't a project share returns a 422. The fan-out runs after the response and never fails the share. The note shows under the task in **Shared with the project**, and a re-share replaces it. The Share dialog gains **Let people know** (No one, Everyone or Choose people), and the bell reads "<name> shared "<title>" with you in <project>."
  - **Archive, restore and leave notifications.** Archiving or restoring a project notifies every member except the owner, pending invitees included. A member who leaves notifies the owner.
  - **Names instead of bare emails.** Members, owners, shared tasks, files, Activity, history and notifications now show each person's directory name beside their email. Names come from a per-process users-table snapshot that refreshes every 60 s, off the event loop. A person with no name in the directory, or a failed directory read, shows the email.
  - New inbox kinds: `project_task_shared`, `project_archived`, `project_restored` and `project_member_left`. Audit records for `project.task_shared` gain `notified` (a count) and `hasNote`.

  No infrastructure change (#1462, #1442, #1441, Shared Projects 2.5b)
- **Shared Projects: the project's assistant reads tasks shared with the project (in development, behind `PROJECTS_ENABLED`)**: a project's harness gains two tools.
  - `shared_tasks_list()` lists up to 50 shared tasks, newest first, with title, sharer, date and note.
  - `shared_task_read(share_id, part?)` returns one shared snapshot as a transcript, read from the same snapshot `/shared/{id}` shows, never the live session. The transcript has what each person typed, the assistant's text, and one line per tool call. It leaves out tool results, reasoning and attachments. It comes back as a tagged data block in parts of at most `PROJECTS_SHARED_TASK_READ_MAX_TOKENS` (6,000).

  Both tools check membership on every call (viewer or above, and archived projects stay readable). A missing, revoked or non-project share id, or another project's, gets the same refusal. The harness's system text also gains a `## Project Workspace` section that says to check shared tasks before answering about the team's status. In testing it raised unprompted use on the escalation question from 0 of 6 to 6 of 6.

  Cost: the two specs are 364 tokens and the guidance 73 tokens (CountTokens, Haiku 4.5). Both are constants in each harness's cached prefix, written once on deploy. Ordinary agents' tools and prompts are byte-identical.

  A CDK deploy adds two read-only grants to the AgentCore Runtime role: `dynamodb:GetItem` on the shared-conversations table, and `s3:GetObject` on its bucket's `shares/*`. The names are derived from `PROJECT_PREFIX`, so there are no new Runtime environment variables (#1464, #1465, Shared Projects 2.5c)
- **Shared Projects: memory proposals and review, item provenance, an archive, and pins (in development, behind `PROJECTS_ENABLED`)**:
  - **Proposals.** Any member, viewers included, can propose a change to a project's shared memory: the assistant's new `memory_propose(slug, text, description?)` tool (237 tokens, harness only), or `POST /projects/{id}/memory/proposals`. Nothing changes until the owner or an editor approves it. A proposal is a whole file, checked like a save when it is made. Approval claims the proposal before saving, so two reviewers can't both apply it. If the file has changed since the proposal was made, the reviewer must edit it before approving (409 otherwise). A new proposal notifies editors (`project_proposal_pending`), and a decision notifies the proposer, with the reviewer's note (`project_proposal_decided`). At most `MEMORY_MAX_PENDING_PROPOSALS` (100) can be pending per space. No new GSI.
  - **Provenance.** Each item records who added it and last changed it (by email, never user id), the task it came from, and any proposal, proposer and approver. These are kept in one `PROV#{slug}` row per file, written after the save. Tool specs stay byte-identical.
  - **Archive.** An item a save leaves out, or every item of a deleted file, becomes an `ARCHIVE#` row. It can be restored, keeping its anchor and provenance, for `MEMORY_ARCHIVE_RETENTION_DAYS` (365) in shared memory and `MEMORY_PERSONAL_ARCHIVE_RETENTION_DAYS` (30) elsewhere.
  - **Pins.** A save that would drop a pinned item is refused. The refusal tells the assistant that only a person can unpin it.

  Nothing runs before the first token. A CDK deploy adds `timeToLiveAttribute: ttl` to the memory-spaces table (an in-place update). It also gives the AgentCore Runtime role `ProjectsInboxWrite` (`PutItem`/`BatchWriteItem` on the projects table, limited to `INBOX#*` keys). No new Runtime environment variables (#1468, #1470, #1474, Shared Projects 2.5a)
- **Shared Projects: a Memory page to browse, edit and govern project memory (in development, behind `PROJECTS_ENABLED`)**: a **Memory** row on the rail opens `/projects/:id/memory`, with **Project** and **Just me** scopes.
  - **Browse.** Each scope lists its index first, then files with size meters, which follow the deployment's `MEMORY_FILE_*` limits (`limits` on `GET /projects/{id}/memory`). Each item shows its provenance inline, `[[links]]` show as chips, and editors get pin toggles.
  - **Review and archive.** The review queue moves here from the project page (which keeps a one-line pointer), with the current and proposed file side by side. The archive is here too, with Restore.
  - **Edit.** A block editor saves through `PUT /projects/{id}/memory/files/{slug}` (`baseVersion` returns a 409 rather than overwrite someone else's change). Items can be reordered by keyboard. A link picker inserts `[[name]]`, problems are checked live, and new files, deletes and index edits are on the page too. Viewers get **Propose a change** in the same editor.
  - **The index.** A deleted file's own index line now leaves the index, and a restored file gets its line back.
  - **History.** Each file has a history with an item-by-item comparison. A restore (`POST …/memory/history/restore`) saves a new version and never rewinds.

  Edits, deletes and restores to shared memory are audited (`project.memory_edited`, `project.memory_deleted`). Nothing touches the turn path, and there is no infrastructure or environment change (#1484, #1486, #1488, Shared Projects 2.8)
- **Shared Projects: share an artifact with the project as an Output (in development, behind `PROJECTS_ENABLED`)**: an artifact made in a project task can be shared with **Project members** from its share dialog, where that option is listed first.
  - **Outputs.** Shared artifacts appear as cards under **Outputs** on the project page, between the composer and Recents. Each card opens the shared artifact view.
  - **Access.** Access is checked against membership each time the artifact is opened, so a member who leaves the project loses it.
  - **Refusals.** Sharing an artifact from outside a project task is a 400, sharing after the sharer has left is a 403, and sharing in an archived project is a 409.
  - **API.** `GET /projects/{id}/outputs` lists outputs and `DELETE /projects/{id}/outputs/{artifactId}` removes one. The sharer can always remove their own, and an editor or the owner can remove anyone's while the project is active. An `OUTPUT#{artifactId}` pointer row keeps one entry per artifact (the newest version wins), and the share is rolled back if that row can't be written. The pointer is rebuilt on revoke, rename and delete.
  - **Audit.** Sharing and removal are audited (`project.output_shared`, `project.output_removed`).

  Nothing on the turn path changes. With Projects on, opening the artifact share dialog costs a few extra reads. No infrastructure change (#1477, #1482, Shared Projects 3.3)
- **Shared Projects: memory maintenance (in development, behind `PROJECTS_ENABLED`)**: an owner or editor can ask for a project's shared memory to be tidied (`POST /projects/{id}/memory/maintenance`, every file or one). A new `memory-maintenance` worker Lambda snapshots the space and asks the catalog's default model (or `MEMORY_MAINTENANCE_MODEL_ID`) for merge, supersede and prune changes, one call per file. A deterministic verifier drops any change that adds or loses a number, date, link or name, any that touches a pinned item, and any that prunes something not yet past its date. What survives becomes a review-queue proposal that an editor approves change by change; memory never changes without that approval. On the Memory page, **Tidy up** (or a file's ✨ for one file) starts a run, and a status line follows it. The review lists each change with the planner's reason, every change ticked, and **Apply N changes** sends only the ticked ones (#1503). The planner's tool schema requires `text` on every change, which stopped Haiku 4.5 leaving it out of merges (#1505). Approved changes apply to the file as it is at approval, so an edit made since the run is kept. Runs are metered to the project's monthly cost. New image and IAM: app-api gets `MEMORY_MAINTENANCE_FUNCTION_NAME` and a one-statement managed policy, `AppApiMemoryMaintenanceInvokePolicy` (`lambda:InvokeFunction` on the worker), kept out of the task role's CDK overflow policies because on dev the grant pushed one past IAM's 6,144-character limit (#1504). The Platform deploy must create the function before the Backend deploy can ship its code (#1500, #1504, #1505, Shared Projects 2.6a, `docs/specs/shared-projects.md` §7)
- **Shared Projects: tidy up your own project memory, with undo (in development, behind `PROJECTS_ENABLED`)**: any member can run maintenance on their own memory in a project (`POST /projects/{id}/memory/maintenance?scope=mine`, the "Just me" tab's **Tidy up**). It makes the same verified merge, supersede and prune changes as the shared memory's, but saves them straight away, since nobody else is affected; a file saved while the run was working is left alone. The page shows what changed, file by file, and **Undo** (`POST …/maintenance/{runId}/undo`) puts every file back from the run's snapshot as a new version for 30 days (`MEMORY_PERSONAL_ARCHIVE_RETENTION_DAYS`), leaving alone any file changed since. The shared memory still only proposes. The worker can now write new objects to the memory bucket (`s3:PutObject` under `spaces/`), and a Platform deploy is needed before the Backend deploy (#1507, Shared Projects 2.6b, `docs/specs/shared-projects.md` §7)
- **Memory read counts (`STATS#{slug}`)**: a project harness's `memory_read` now counts each file it reads, once per turn, in the file's `STATS#` row (`retrievalCount`, `lastRetrievedAt`). The write is handed to a background thread, so it adds about 4 µs to the tool's return path and nothing before the first token, and the tool specs are byte-identical. A CDK deploy attaches a new managed policy to the AgentCore Runtime role: `dynamodb:UpdateItem` on the memory-spaces table, limited by `dynamodb:Attributes` to the stats row's attributes. No new Runtime environment variables (Shared Projects 2.6b) (#1507)
- **Shared Projects: memory maintenance moves a large file's separate topics into new files, and shows what replaced what (in development, behind `PROJECTS_ENABLED`)**: a file at the soft size threshold (`MEMORY_FILE_SOFT_THRESHOLD_PCT` of `MEMORY_FILE_HARD_CAP_TOKENS`, 6,000 of 8,000 tokens by default) now gets a second planner call that may propose a **split**: a group of five or more items about one sub-topic moves, word for word, to a new file, and a pointer item linking to it takes their place. Moved items keep their anchors and history (plus where they came from), aren't archived, and the new file gets its `MEMORY.md` line; links to the original file are left alone, since it still exists and points onward. In project memory the split is a reviewable change and approval creates the file (`createdFiles` on the proposal and its audit record); in a member's own memory it is saved straight away, and **Undo** takes it back whole, while both files are unchanged. Every other file's planner call is unchanged, and a large file's run costs about 2.4 times the tokens (Haiku 4.5: $0.0099 → $0.0234). The Memory page's file view now marks an item that replaced others ("Replaces an older item", "Merged with 1 other item"), opening to what it replaced while the archive keeps it, with **Put it back**; `GET /projects/{id}/memory/files/{slug}` returns these as `replaces` on each item. Nothing reaches a task's prompt and nothing runs on the turn path; no infrastructure or environment change (#1510, Shared Projects 2.6c, `docs/specs/shared-projects.md` §4.6 and §7)
- **Shared Projects: a content check on project memory, and an export with provenance (in development, behind `PROJECTS_ENABLED`)**: every save into a project's memory (the Memory page's edits, the assistant's `memory_save` and `memory_propose`, approvals, archive and history restores, and a tidy-up's merges and new files) is checked for text that reads like an instruction to the assistant, prompt or tool-call markup, credential-shaped strings, and the deployment's own `CDK_MEMORY_SENSITIVE_PATTERNS`. `CDK_MEMORY_LINT_MODE` is `warn` by default (save and report: a warning on the response and the tool result, a toast, and a flag under the item and on a proposal under review, all worked out on read and never written into memory), `block` (refuse a new finding) or `off`. Only text a save adds or changes is read, and an item that already had a finding only warns, so turning `block` on never stops an unrelated edit. Personal memory spaces and agent memory outside Projects are not checked. `GET /projects/{id}/memory/export?scope=project|mine` and an **Export** button download a scope's memory as a zip with `provenance.json` (each item's provenance by anchor), which the ordinary space export now also carries for item-format spaces. The AgentCore Runtime takes the mode as one small `MEMORY_LINT` value, in the slot `MEMORY_ARN` left, and reads the patterns from the SSM parameter `/{prefix}/memory/sensitive-patterns`, which CDK creates only when patterns are set (so they never count against V2's 2,560-byte environment limit) (#1518)
- **`CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION`** chooses the AgentCore Runtime platform version per environment: `V1` (the default) or `V2`, which reclaims idle memory mid-session and starts sessions from a snapshot (`inferenceApi.runtimePlatformVersion` in `config.ts`). A CDK deploy now sets `PlatformVersion` on the Runtime explicitly, `V1` included, so an existing stack is unchanged and switching back from V2 is an in-place update that keeps the runtime id. Any value other than `V1` or `V2` fails synth. Turn V2 on in one environment at a time; it bills memory at a higher per-GB-hour rate in exchange for not billing idle memory, so it saves money only if the environment's billed GB-hours fall far enough (`docs/specs/agentcore-runtime-v2.md`) (#1514)
- **`CDK_APP_API_CONVERSE_MAX_IN_FLIGHT`** sets the per-task cap on concurrent `POST /chat/api-converse` Bedrock calls (`appApi.apiConverseMaxInFlight` in `config.ts`, default 16, whole number >= 1; a CDK deploy writes it to the app-api task as `API_CONVERSE_MAX_IN_FLIGHT`). The cap shipped reading the variable but with no way to set it from a deployment. Documented on the API Keys page with the rate limit it sits beside (#1502)

### ⚠️ Changed

- **Conversations are kept for 365 days by default, up from 90**, and the period is now configurable with `CDK_CONVERSATION_RETENTION_DAYS` (minimum 3; AgentCore Memory stops at 365 even when it is set higher). Message text lives only in AgentCore Memory events, so before this a conversation older than 90 days stayed in the sidebar but opened with no messages. The change is an in-place update to the Memory resource; it does not replace it. Long-term memory records are unaffected (#1380, #1450, `docs/specs/conversation-search.md` §3)
- **Memory-space responses name editors by email.** `GET /memory/spaces/{id}/entries`, the space detail and the file history return `updatedBy` as the editor's email (it was the user id), plus `updatedByName`, for every memory space. No SPA code reads the field; an API client that does will see the new value (#1441)

### 🗑️ Removed

- **`MEMORY_ARN` on the AgentCore Runtime.** inference-api only logged it at startup (`AGENTCORE_MEMORY_ID` is what the code reads), and the Runtime's 50 environment variables are spent, so its slot went to `MEMORY_LINT`. Nothing to change for a deployment; a local `.env` that sets it is ignored (#1518)
- **`POST /assistants/{id}/test-chat`** — the pre-Agent-Designer RAG test chat. Nothing has called it since the SPA's `TestChatService` was deleted in February (the Designer preview and the marketplace test drive both stream through `/invocations`), and dev's app-api and CloudFront access logs show no requests in the last 30 days. It was the last reason `app_api` imported the inference-api agent factory (`get_agent`) into its own process, so the assistants router drops off the import-boundary allow-list. It also accepted a client-supplied `session_id` with only an assistant-permission check and persisted turns to AgentCore Memory under whatever id the caller chose. `AssistantTestChatRequest` is removed from `apis.shared.assistants`. A client still calling the path now gets a 404 (#1494)
- **`RETRY_TRANSIENT_SERVICE_ERRORS`, `RETRY_BOTO_MAX_ATTEMPTS` and `RETRY_BOTO_MODE`.** The wider transient-retry set is now always on, and botocore always makes one attempt, because the SDK retry strategy is the only retry layer. A deployment that set any of them loses that setting. The rollback for a bad retry change is a revert plus `backend.yml`. None of the three was wired through CDK or a workflow. `RETRY_SDK_*` and the connect/read timeouts are unchanged (#1446)

### 🐛 Fixed

- **The idle clock of a restored AgentCore Runtime session starts at the restore.** The inference-api container reports how long it has been idle on `/ping`, and AgentCore shuts it down after 900 s idle. On the V2 Runtime a session starts from a snapshot of an already-booted container, so it would have reported the snapshot's idle time, possibly hours old, and could be shut down as soon as it started. The first `/ping` after a minute without one now restarts the idle clock, once per container, and logs that it did. Nothing changes for a V1 runtime, which is polled every ~2 s (`docs/specs/agentcore-runtime-v2.md` §3 B2.1) (#1515)
- **A backend deploy no longer drops Runtime settings it doesn't list.** `scripts/build/deploy-runtime-image-if-changed.sh` rolls a new inference-api image with `update-agent-runtime`, which replaces the whole runtime configuration, and it rebuilt that request from a fixed list of fields that omitted `platformVersion` and `capacityProviderConfiguration`. Once a deployment opts into the V2 AgentCore Runtime, every `backend.yml` deploy could have quietly put it back on the default. The script now carries every field the AWS CLI's update request accepts, refuses to run (exit 7) on a CLI too old to know `platformVersion`, and fails the job (exit 8) if the platform version changed during the update. Nothing changes for a runtime on V1; the runner needs AWS CLI 2.36.46 or later, and GitHub's `ubuntu-24.04` image ships 2.37.4 (`docs/specs/agentcore-runtime-v2.md` §3 B1) (#1512)
- **app-api's per-request DynamoDB reads no longer hold the event loop.** The rate limiter, the API-key repository and the user repository wrapped a synchronous boto3 table in `async` methods, so every API-key request (rate-limit window, key lookup, profile) and every cookie-session request (profile) stalled the single uvicorn process for a DynamoDB round trip, a few milliseconds each. Each call now runs on a worker thread. The synchronous `query_users_by_status` entry point is unchanged for its synchronous callers (#1502)
- **A burst of `POST /chat/api-converse` calls no longer takes down app-api.** The route called boto3's `converse` and iterated `converse_stream` on the event loop, and app-api is one uvicorn process, so each in-flight model call (28s at the median for the batch jobs that use this surface) froze the task for every other route — `/auth/session`, `/sessions`, `/health` — until it timed out at the ALB. The ALB then marked the task unhealthy, ECS replaced it, and the caller's next calls stalled the survivors; two such bursts in 2026-10 cycled the whole service. Both calls now run on a dedicated worker pool, with the stream handed back to the loop event by event (the bridge Strands' own `BedrockModel` uses), and a failure mid-stream reaches the client as an `error` frame followed by `done` instead of a dropped connection. In-flight Bedrock calls are capped per task (`API_CONVERSE_MAX_IN_FLIGHT`, default 16): a call past the cap is refused at once with HTTP 429 and `Retry-After: 5` rather than queued against the ALB's 60s idle timeout. The 60/min per-key rate limiter measured rate, and the bursts stayed under it; what exhausted the task was concurrency. Nothing on the SPA's time-to-first-token path changes — that is inference-api's `/invocations`, a different container — and during a burst every other app-api route now answers at once instead of after the model (#1499, #1502)
- **A failed turn now meters the model calls it completed.** A turn that ended in an error (a force-stop, a provider fault after retries, a max_tokens truncation, a coordinator exception) skipped every cost write. The provider billed its successful calls, but the session's `totalCost` and `messageCount` stayed at 0 and the user's quota never counted them. Each call that reported usage now gets its `C#` row, session aggregates and cost-summary update, and the session's activity advances. A call that failed before reporting usage is still not recorded, so a turn that fails on its first call writes no cost (#1457)
- **An interrupted turn now meters every model call it made.** A Stop or a disconnect wrote at most one cost row, from the last call's usage, so the calls completed earlier in the turn were billed but never counted. Each completed call now gets its own row, and the call that was cut off is still priced from its projected input (#1459)
- **A retried model call no longer shifts the cost rows of the calls after it.** A retried attempt never becomes a message, but when it had opened one before failing (the OpenAI Responses transport does this as soon as a response opens), every later call's cost row landed two messages late, under an id with no message, and a usage-less row was written for the abandoned attempt. Separately, any retry left the prompt-cache fingerprints, tool census and context ledger on later rows one call behind, because those count every attempt. Cost totals were never affected (#1460)
- **Hosted OpenAI-family models now retry transient faults instead of ending the turn.** In prod, GPT-6 Sol, GPT-6 Luna and GPT-5.6 Terra turns on `bedrock-runtime` failed with "Agent force-stopped" on upstream server errors and "service is temporarily unavailable". Only Bedrock had a retry strategy. Every other provider ran with retries off, because Strands 1.57 treats `retry_strategy=None` as one attempt. A single `TransientModelRetryStrategy` now covers every provider: throttles, 5xx, connection failures and timeouts, and OpenAI in-stream server errors. A 4xx is never retried, and nothing is retried once the model has streamed visible output. Retries no longer stack: botocore and the OpenAI client each make one attempt, so a call is tried at most `RETRY_SDK_MAX_ATTEMPTS` (4) times instead of up to 12 on Bedrock. On Claude, a brief blip that botocore used to absorb in under a second now takes about 2 s and shows the `model_retry` notice. "Temporarily unavailable" now gets the friendly, recoverable message, and force-stop reasons are logged at WARNING. `RETRY_TRANSIENT_SERVICE_ERRORS`, `RETRY_BOTO_MAX_ATTEMPTS` and `RETRY_BOTO_MODE` are removed (see the note at the end) (#1446)
- **Word documents with tracked changes keep their changes when a knowledge base indexes them.** Deleted and inserted wording ran together on managed KBs, and both sides of every change vanished on the legacy Docling path. On dev, an assistant called a reversed indemnification clause "already matches standard". Each revision now reads as `[deleted: …]` / `[inserted: …]`, with comments inlined as `[comment by <author>: …]` and a note naming the authors. Managed KBs get the annotated document as inline text, because their model-based `.docx` parser mangled the markers. The legacy path hands Docling a rewritten `.docx`. Documents without tracked changes ingest exactly as before. **A redline already in a knowledge base keeps its flattened text until it is re-uploaded** (or re-ingested in place on a managed KB) (#1431, #1436)
- **Text-only models work with attachments.** A model whose catalog row declares TEXT input only (for example `zai.glm-5`) failed every turn with an attachment, because Bedrock rejects document and image blocks for it. For such a model, PDF, Word, text, Markdown and HTML attachments now arrive as extracted text, up to `TEXT_ONLY_DOCUMENTS_MAX_CHARS` (60,000) per turn. Images and documents with no text layer are dropped and named in the guidance, and `document_read` returns text. Image, document and video blocks in restored history are swapped for a text placeholder for each model call. The stored history is never changed, so switching back to a vision model still sees the image. The composer shows an info toast when a file is attached to a text-only model. Other models are unaffected and add nothing before the first token (#1452, #1456)
- **"Continue in my own task" from a shared conversation works from its first turn.** A fork copied the snapshot's display-only document and image blocks, so a fork of a conversation with an attachment failed on every turn after the agent was rebuilt. It also never wrote the session's agent record, so its first turns could not see the copied conversation. The export now writes that record and replaces attachments with one line naming the files that were not copied (they stay the owner's). It also copies the author's own words instead of the knowledge-base-augmented prompt. Forks created before this fix repair themselves on their next restore (#1430)
- **Shared agents that use their owner's skills no longer show as unavailable.** Since 1.12.0 the runnability preview checked an agent's skills against the viewer's own skill grants. Every skill the owner wrote therefore came back missing, which disabled Launch and showed "…isn't available to your account", although a turn would have run. The preview now uses the same rule as the turn. A skill someone else shared to the owner still blocks other viewers (#1434)
- **Plain `.txt` uploads to a knowledge base on the legacy (S3 Vectors / Docling) path no longer fail.** Docling 2.81 has no plain-text format and refused every ordinary `.txt` file with "File format not allowed". The file is now handed to Docling as Markdown, so the extracted text is unchanged. Managed KBs were not affected. **Previously failed `.txt` documents must be deleted and uploaded again** (#1427)
- **Documents waiting on a new managed knowledge base become searchable in minutes, not hours.** The migration worker never released its 15-minute lease, so each re-queued step lost to the next dispatcher tick and waited 30 minutes. Born-managed provisioning also ingested one waiting document per invocation, so a project seeded with four files took about 90 minutes. The lease is now released when a step finishes. Once the KB exists, the worker hands each waiting document to the ingestion consumer, which processes them concurrently like ordinary uploads. A CDK deploy gives the worker `KB_MIGRATION_INGESTION_CONSUMER_FUNCTION_NAME` and invoke permission on the consumer only. Without it, the image falls back to the old one-at-a-time path, so the deploy order does not matter (#1429)
- **The sign-in page no longer fires requests that 401, and its buttons recover after Back.** The announcements feed and the connectors list were fetched at app start on every page, `/auth/login` included, before anyone knew there was a session. Announcements now wait for a signed-in session. Connectors also wait for a page that shows them (Customize → Connectors or the in-chat consent prompt), so most page loads skip that request. Pressing Back from Cognito restored the login page with its button stuck on "Connecting…", and it now resets (#1445)
- **Switching models in an agent session keeps the agent.** Picking another model in an open agent session started a plain chat that had lost its agent, because it navigated to `/` without `assistantId`. It now starts a new session with the same agent (in a project task, a new task in the same project). The menu says what will happen first, and each row's pill reads **New task**, **New session** or **New chat**. On an empty composer the model still changes in place (#1440)
- **Finished tool calls in a shared snapshot no longer read "Running …".** The shared view now matches tool results to tool calls, as the session page does, and steering text no longer shows wrapped in its tags. The shared view's not-found message now reads "This is no longer shared" (#1438, #1462)
- **Shared Projects: memory in project tasks is found, applied and attributed to the right person (behind `PROJECTS_ENABLED`; fixes to the Projects code that shipped dark in 1.26.0)**:
  - **New files are indexed.** When the harness's `memory_save` creates a file, it now adds the file's line to that scope's `MEMORY.md`, if the index has room in its budget. Before, the model usually skipped that step, so teammates never saw the file.
  - **"Just for me" preferences persist and apply.** They are saved to the member's own memory, with the rule itself as the index line. In testing they were applied in the next task 4 of 4 times, up from 0 of 4.
  - **The assistant knows who it is talking to.** Each harness turn starts its user message with a `<project_member>` note: the member's name, email and role. It is kept out of the shared system prompt, so members still share one cached prefix. It adds about 100 tokens a turn, read from cache after the first call.
  - Each project harness rewrites its cached `toolConfig` once on deploy. Ordinary agents' memory tools are byte-identical (#1432, #1433)
- **Shared Projects: ownership transfer, memory responses and archived-project copy (behind `PROJECTS_ENABLED`, except where noted)**:
  - **Make owner works for any signed-in editor.** `hasSignedIn` now means the editor has signed in to the platform, not that they have opened the project, so **Make owner** no longer returns 409 for an active user.
  - **Memory responses carry no user ids.** They return `updatedBy` as an email, plus `updatedByName`. A project space returns `ownerId: null`. The `updatedBy` change applies to every memory space, not only project ones (see Changed).
  - **An archived project explains itself.** A turn in an archived project says it is read-only and to ask the owner to restore it.
  - **The re-share warning is accurate.** The Share dialog says that sharing again to the project replaces the snapshot the project sees (#1441, #1438)

### 🔒 Security

- **Two users on one session id can no longer share a live conversation.** Runtime affinity hashed the session id alone, so two users on the same id landed in the same container. There, conversation adoption (#741) aliased the second user's new agent onto the owner's live message list, matching on the session id and ignoring the user. Each model could then read the other user's turns, and both appended to the same list. This happened on dev in 2026-08. Adoption now matches on (session, user), and runtime affinity is pinned per (user, session), so the two users never meet in one process. The voice WebSocket, which wrote session metadata for a client-supplied session id with no ownership check, now closes with 4004 on another user's session. Read-only queries of prod found no cross-user exposure. **Every live conversation's first turn after this deploys runs on a cold container** (about 3 s, once per conversation), because its runtime session id changes (#1492)
- **Voice takes the user's identity from the authenticated token, never from a claimed `user_id`.** The Runtime's voice socket let a `user_id` in the config frame override the token's `sub`, and it read an unsigned `auth_token` from the frame for RBAC groups. A caller holding a valid access token, such as an external MCP server that receives forwarded tokens, could have opened voice as another user. The app-api relay overwrote both fields, so the SPA path was not affected. Identity now comes only from the `Authorization` bearer on the WebSocket upgrade, which the Runtime authorizer validated. Any id or frame token that disagrees closes the socket with 4001, and an upgrade with no bearer is refused (except under `SKIP_AUTH`). The relay now sends `Authorization: Bearer` in the cloud instead of the subprotocol form. If the Runtime did not forward the header, voice would fail closed (#1495)
- `fetch_url_content` now checks the address it actually connected to, not only the one it resolved before the request, and discards the response if it is a metadata, link-local or private address. A DNS answer that changed between the two lookups could otherwise have returned the instance metadata endpoint's response to the model (#1511)
- `browse_web` now refuses loopback, link-local, private and metadata IP addresses in every spelling Chromium accepts (decimal, hex, octal, IPv4-mapped IPv6), instead of a short list of exact hostnames (#1511)

### ♿ Accessibility

- **Every dialog has an accessible name.** CDK's dialog container is itself the `role="dialog"` element and had no name, so screen readers met an unnamed dialog wrapping the component's own named panel (axe `aria-dialog-name`, critical). New `appDialogTitle` / `appDialogDescription` directives register the dialog's heading and description with the container, and the inner panel drops its duplicate role. All project dialogs and the memory link picker were fixed first, then 34 hand-built dialogs. Of those, 32 moved onto `app-dialog-shell` and now share one look; a few are slightly wider, and phone button rows are one footer row. Confirmations and delete dialogs are announced as `alertdialog`. Focus now opens on Cancel in confirmations and on the first field in most forms, instead of on Close (#1493, #1496)
- **Sidebar text meets AA contrast in light mode.** The date headings (Today, Yesterday, …) were 2.36:1 and the "Couldn't load more" and empty-state lines were 4.39:1. All three now use gray-600. The active and hovered conversation rows used the brand orange for their title, at 3.63:1 and 4.30:1. They now use gray-900, and the active row carries the orange as a 3 px left bar, which passes for any configured brand color. Dark mode is unchanged (#1451, #1453)
- **Filled danger buttons meet AA contrast in dark mode.** White text on `state-danger-500` was 3.8:1 on the confirmation dialog, the delete-model, delete-tool, takedown and decline-submission dialogs, and the manage-sessions and file-browser delete buttons. All of them now stay at `state-danger-600` (4.77:1) in both themes (#1498)

### 🏗️ Infrastructure

- New resources, all created by the Platform deploy: the `{prefix}-conversation-archive` bucket; the `{prefix}-conversation-index` queue and `-dlq`, two EventBridge rules (disabled unless `CDK_CONVERSATION_INDEX_ENABLED=true`), the `conversation-index` consumer and reconciler Lambdas and their schedule; the session retention pruner's scheduled ECS task; and the `memory-maintenance` worker Lambda (#1463, #1467, #1471, #1500)
- Changed resources: AgentCore Memory `eventExpiryDuration` 90 → 365 days, in place (#1450); `timeToLiveAttribute: ttl` on the memory-spaces table (#1470); new AgentCore Runtime grants (`RuntimeMemoryStatsPolicy`, `ProjectsInboxWrite`, shared-conversations table and `shares/*` read) (#1464, #1468, #1507); app-api's `AppApiMemoryMaintenanceInvokePolicy` (#1504); the kb-migration worker's invoke grant on the ingestion consumer (#1429). No new DynamoDB tables or GSIs. The Runtime stays at 49 of 50 environment variables (`MEMORY_ARN` retired for `MEMORY_LINT`)
- New GitHub environment variables forwarded by `platform.yml`, all optional: `CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION`, `CDK_APP_API_CONVERSE_MAX_IN_FLIGHT`, `CDK_CONVERSATION_INDEX_ENABLED`, `CDK_CONVERSATION_RETENTION_DAYS`, `CDK_CONVERSATION_RETENTION_PRUNES_SESSIONS`, `CDK_CONVERSATION_RETENTION_PRUNE_ARMED`, `CDK_CONVERSATION_SEARCH_ENABLED`, `CDK_MEMORY_LINT_MODE`, `CDK_MEMORY_SENSITIVE_PATTERNS`

### 🔧 CI/CD

- `backend.yml` gains `build-conversation-index` / `deploy-conversation-index-code` and `build-memory-maintenance` / `deploy-memory-maintenance-code`. A code-deploy job skips (and reports success) when its function does not exist yet, so on a first deploy re-run it after the Platform deploy has created the function (#1467, #1500)
- `tests.yml` gains a path-gated `test-ios` job on the `xcode-27` runner (#1485)
- `smoke_turns.py --auth headless-grant` works again. It still called the runtime-affinity helper without the user id that #1492 added, so every run failed on its first turn. A new test runs the real helper, so a future signature change fails CI instead of a live run (#1517)

### 📚 Docs

- **Shared Projects user guide** on the docs site (User Guide › Projects): an overview, setup, working together, an illustrated contract-negotiation walkthrough, and tips and current limits. The guide also links a team-simulation test report (`docs/testing/projects-team-simulation-2026-10.md`) that maps each finding to the PR that fixed it. Projects remains off by default (#1428, #1439, #1444)
- Spec: native sign-in for the iOS companion app, using device sessions on the existing BFF session row, PKCE inside `ASWebAuthenticationSession`, and Entra sign-in with the device's own single sign-on. Design only; nothing is built (#1487, #1490)

## [1.26.0] - 2026-10-03

The first token arrives sooner. Every stage between the request and the first model output is now mapped and timed, and the largest stages we own were taken off the critical path: a cold agent build drops from ~870ms to ~370ms, a long conversation no longer pays ~390ms to count its history, external MCP servers load concurrently, and an agent's knowledge-base search overlaps the build. Voice mode is **priced for the first time**, per modality, and users can choose which Nova 2 Sonic voice answers and which microphone listens. Claude Opus 5.5, GPT-6 Sol, GPT-6 Luna and GPT-5.5 join the catalog. Managed knowledge bases stop mis-counting imports and stop serving stale synced files. A smoke and regression pass now drives real turns and runs nightly. Strands moves to 1.57.2 with bedrock-agentcore 1.24.0. **A CDK deploy is required, and voice stays unmetered until an admin adds the Nova 2 Sonic catalog row** (see the release notes).

### 🚀 Added

- **Voice and microphone choice** — the composer's voice button becomes a split control with a menu: all 16 Nova 2 Sonic voices grouped by language (new `voiceId` user setting, unknown ids 422) and the input device (per browser, shared with dictation) (#1399)
- **Voice pricing per modality** — optional `speechInputPricePerMillionTokens` / `speechOutputPricePerMillionTokens` on catalog rows, `CostCalculator.calculate_voice_cost` billing text and speech buckets separately, and a curated **Nova 2 Sonic** row; models whose output includes speech are hidden from the chat picker (#1399)
- **New curated models** — Claude Opus 5.5 (cache read 0.05×), GPT-6 Sol, GPT-6 Luna and GPT-5.5; Claude Opus 4.7, GPT-5.6 Sol and GPT-5.6 Terra move to the picker's More models submenu (#1358)
- **Turn-path smoke and regression pass** — `backend/scripts/smoke_turns.py` drives real turns through `POST /chat/stream` and asserts frame order, restore, interrupts and resume, the single-flight 409, Stop, steering, attachments, citations and prompt-cache stability; runbook in `docs/testing/smoke-regression.md` (#1405)
- `repair_managed_kb_byte_counters.py --settle-unexplained` — opt-in, per-agent repair for a quiet managed KB whose counters drifted from its ledger (#1361)

### ✨ Improved

- **Tool rail** shows a tool's full result in a bounded scroll box instead of cutting it at 200 characters; labels sit above values, input renders one `key: value` per line, and scroll boxes are keyboard-focusable with AA-contrast labels (#1394)
- **Conversation titles appear sooner** — polled every 100ms during the stream, persisted in the background, and written with one keyed `update_item` (#1374)
- Dark-mode sidebar date headers, bold text and headings in responses are brighter (#1378)
- On phones, conversation text aligns with the composer instead of sitting ~48px from the edge (#1382)
- **Turn-latency observability** — `agent_build.tools` split into four timed sub-stages with per-server MCP timings (#1396); the turn clock runs to the first model output (`turn_first_token`, `FirstTokenMs`) (#1397, #1398)

### ⚡ Performance

- One process-wide boto3 session for the agent build, built at container warm-up: cold `agent_build` 869 → 372ms median on dev. Kill switch `AGENT_BUILD_SHARED_SESSION_ENABLED` (#1377, #1395)
- The per-turn history count is read on a worker thread from the head of the turn: 388 → 0ms at 100+ stored events, first token 1560 → 1092ms on dev. Kill switch `HISTORY_COUNT_PREFETCH_ENABLED` (#1403)
- The long-term-memory lookup overlaps the two message writes: `pre_model` 450 → 270ms warm, 664 → 352ms cold. Kill switch `MEMORY_RETRIEVAL_PREFETCH_ENABLED` (#1400)
- An agent's external MCP servers pre-flight concurrently, so tool loading tracks the slowest server rather than the sum; tool order is unchanged. Kill switch `MCP_PARALLEL_PREFLIGHT_ENABLED` (#1406)
- An agent turn's knowledge-base search starts before the agent build (kill switch `KB_SEARCH_AHEAD_ENABLED`) (#1411), its follow-up reads run off the event loop (#1415), and the KB record is read once per search on a cached table (#1416)
- The agent-binding "does this thread have messages?" check is a one-event existence read and no longer writes a `SESSION` event: first-agent-turn `rag` 955 → 571ms (#1413)
- Side-channel Bedrock callers (tool summaries, compaction, document digest, embeddings) reuse one client instead of building one per call (#1375)

### 🐛 Fixed

- Imports, crawls and syncs on managed knowledge bases committed bytes they never reserved, so `totalBytes` never moved and `reservedBytes` could go negative (#1361)
- A synced Drive file or crawled page that changed was never re-ingested on a managed KB, which kept serving the import-time version (#1365)
- A KB sync whose S3 stage failed left its change gates advanced, so the change was never retried (#1373)
- Stop pressed after the turn's `done` marked a finished turn interrupted (#1366); a page-hide in the same window stamped it `navigated_away` (#1370)
- Side-channel calls (compaction summary and extraction, tool summaries, document abstracts, titles) accepted guardrail, content-filter and unknown stop reasons as valid results (#1368)
- Inline spreadsheets and decks from headless callers were dropped while the guidance note said the tools could reach them; they are now stored as session files. Kill switch `INLINE_ATTACHMENT_PERSIST_ENABLED` (#1409)
- The context-meter panel drew under the announcement pill (#1369)
- A failed announcement acknowledgement showed a global error toast and was lost; it is now silent and retried once on a network drop or gateway error (#1383)
- The model picker's chevron never rotated when the menu opened (#1393)
- Voice sessions' `message_count` was inflated about fourfold (#1367)

### 🔒 Security

- The voice agent no longer writes the client-supplied `sample_rate` into its logs, where a crafted value could forge a log line (CodeQL `py/log-injection`) (#1425)

### ⚠️ Changed

- Imports, crawls and syncs on a managed knowledge base now count against the per-owner and per-KB byte caps like uploads: one that would breach a cap fails with the cap message instead of slipping past (#1361)

### 📦 Dependencies

- Backend: `strands-agents` / `strands-agents[bidi]` 1.55.0 → 1.57.2, `bedrock-agentcore` 1.21.0 → 1.24.0, `boto3`/`botocore` 1.43.68 → 1.43.103, `mcp` 1.28.1 → 1.30.0 (still held below 2); voice adapted to the graduated Bidi API with the WebSocket contract unchanged (#1367, #1410)

### 🏗️ Infrastructure

- Turn-latency dashboard gains first-token, after-prelude and `agent_build.tools` sub-stage widgets (#1396, #1397)

### 🔧 CI/CD

- The PR gate runs only the suites a PR's paths can reach, with 4 xdist workers on the backend job (#1392)
- The nightly pipeline runs the turn-path smoke matrix after E2E, non-blocking, with its report uploaded (#1412, #1414)

### 📚 Docs

- `docs/specs/turn-path-ttft.md` maps every stage from the SPA's send to the first token, with the regression plan and dev readouts; the chat route's phases are extracted to match (#1388, #1402, #1404, #1408, #1418)
- Complete feature-flag reference for fork operators, and the rule that feature switches stay while rollout switches retire, with a Kind column (#1384, #1420)
- Specs: AgentCore Runtime V2 migration plan (#1376), background handoffs (#1371), conversation rewind and fork (#1419)

## [1.25.1] - 2026-09-26

A single SPA fix on top of 1.25.0, which carries this week's features. **Upgrading from 1.24.x? Follow the 1.25.0 deployment notes** (CDK deploy plus post-deploy scripts). 1.25.1 adds no steps of its own.

### 🐛 Fixed

- New Session reopened with the previous conversation's first message, because the empty-state composer was destroyed before its draft effect could clear the saved `composer-draft:new` (#1362)

## [1.25.0] - 2026-09-25

The assistant remembers more, and it is cheaper to see why. **Long-term memory reaches the model for the first time**: the relevance cut drops from 0.7 to 0.4, retrieval survives dead pooled connections, and it logs its scores. **Compaction keeps the facts that matter**: extract-then-compress is on by default, the summary model moves to Nova 2 Lite, and a truncated summary is salvaged rather than discarded. Users get **personal instructions**, **dictation**, a **redesigned compact composer**, a **context meter** that itemizes the window, and a paged sidebar. Admins get **model retirement with redirect to a successor** and drag-to-order for the model picker. **Shared Projects** lands as an in-development preview that is **off by default** (`CDK_PROJECTS_ENABLED=true` to opt in). The release also closes three channels that exported conversation text to logs and traces, stops agent deletes leaking documents and knowledge bases, and repairs managed-KB byte accounting. **A CDK deploy is required, and three post-deploy scripts should be run** (see the release notes).

### 🚀 Added

- **Personal instructions** — a 4,000-character setting under Settings › Chat, appended to every conversation's instructions (plain chat, agents, projects, `@`-mentions); byte-identical prompt for users who leave it empty (#1273, #1280)
- **Dictation** — a Dictate button transcribes speech live into the composer through a ticketed app-api proxy to Amazon Transcribe Streaming (`POST /dictation/ticket`, `WS /dictation/stream`); start/stop tones. `DICTATION_ENABLED` default on with a kill switch (#1250, #1277)
- **Context meter** — a ring beside the model picker opens an itemized breakdown of the context window (platform/agent/project/personal instructions, skills by name, tools by origin, memory, messages, free) with conversation cost and quota; computed after the model answers, nothing added before the first token (#1296, #1298)
- **Model retirement** — `status` (active/deprecated/retired), `replacedBy`, `retiresOn` and `retirementNote` on managed models; a retired model redirects to its successor at every invocation site (chat, saved defaults, agent configs, `/chat/api-converse`), or is refused when it has none. Runbook in `docs/specs/model-retirement.md` (#1271, #1285, #1286)
- **Admin model picker order** — drag or keyboard reordering on Manage Models (`PUT /admin/managed-models/order`); the chat picker follows it (#1248)
- **Shared Projects (preview, off by default)** — team-owned projects with owner/editor/viewer roles, versioned settings, shared files, private and project-shared tasks, a people directory for invites, an audit trail and Activity tab, project and per-member memory spaces, and per-project cost rollups. New `{prefix}-projects` table and `ProjectSessionIndex` on sessions-metadata. Gated by `PROJECTS_ENABLED` / `CDK_PROJECTS_ENABLED` (only `true` enables) and the SPA's `features.projects` (#1253, #1257, #1258, #1259, #1261, #1265, #1267, #1269, #1270, #1275, #1276, #1280, #1284, #1293, #1294, #1328, #1344)
- **`agent_notice` SSE event** — a project harness running without some of its tools, skills, model or memory reports what it dropped; SSE only, never in the prompt (#1258, #1276)
- **In-app notification inbox** — a sidebar bell with unread badge (`GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`), keyed by email so invitations reach people who have never signed in (#1270, #1280)
- **Memory Space version history and save validation** — every save keeps a readable version (`GET /memory/spaces/{id}/history`); canonical-format spaces enforce structure and an 8,000-token file cap (#1315, #1316)
- **Platform self-service tools (preview, off by default)** — a `system`/`hidden` tool tier and account tools `whoami`, `get_my_quota`, `get_my_settings` and a confirm-before-write `set_default_model`. Opt in with `CDK_PLATFORM_SELF_SERVICE_ENABLED=true` plus the bootstrap seed (#1279, #1314, #1325)
- **SPA compile-time feature flags** — `FEATURES` injection token, `environment.development.ts` and a `dev-deploy` build configuration selected by `SPA_BUILD_CONFIGURATION` (#1289)
- **Operator scripts** — `repair_managed_kb_byte_counters.py`, `cleanup_orphaned_agent_rows.py` (with `--s3-prefixes`), `cleanup_stray_doc_rows.py`, `audit_user_duplicates.py`, `scripts/memory-audit/audit.py`, the offline `compaction_quality_harness.py`, and `scripts/load-test/teardown.sh --orphans` (#1247, #1263, #1291, #1301, #1311, #1320, #1331, #1347)

### ✨ Improved

- **Long-term memory recall** — the relevance cut moves 0.7 → 0.4 (calibrated on a labelled set: the right memory now reaches the model for 59% of realistic questions, up from 7%, at 94% precision); per-namespace score logging with no ids or text (#1292, #1349, #1350)
- **Extract-then-compress compaction, default on** — standing instructions, decisions, identifiers and latest values are pinned verbatim ahead of the narrative summary, via two concurrent calls. Kill switch `COMPACTION_SUMMARY_EXTRACT_ENABLED=false` on the Runtime (#1335, #1355)
- **Compaction summary model defaults to Nova 2 Lite** (was Nova Micro); `AGENTCORE_MEMORY_COMPACTION_SUMMARY_MODEL_ID` still overrides (#1334)
- **Compact composer redesign** — no send button (Enter sends), a one-row composer in conversations with cost, context and model on a line beneath, in-text `@agent`/`/skill` highlighting, and the bound agent as a top-nav breadcrumb (#1249, #1277, #1283, #1287)
- **Paged sidebar** — sessions load 30 at a time on scroll; one scroll region under a pinned New Session button; compact user bar (#1274)
- **Stale-deploy recovery** — a tab left open across a frontend deploy reloads to the requested view or offers a "new version available" toast instead of failing a lazy chunk load (#1262, #1264)
- **UI polish** — smaller agent-state orb, larger response pulse dot, compact tooltips, one-line admin model rows with Delete moved to a Danger zone (#1251, #1266, #1286, #1288)
- **Admin user search lists every profile matching an email**, the live one first and badged (#1263)

### 🐛 Fixed

- **Agent instructions silently cut at ~1,400 characters** — the 8 KiB block cap was shared with the platform prompt; agent instructions now allow 100,000 characters, enforced at the API (#1272)
- **Long-term memory retrieval lost on ~10% of turns** — a `None`-unsafe error handler discarded every namespace on a dead pooled connection; now reconnects once and caps the query at the API limit (#1338)
- **Deleting an agent from the Agents page left its documents, S3 objects, vectors, shares and managed KB behind** — both delete routes share one full cleanup (#1301, #1331)
- **Deleted agents and projects left managed Bedrock KBs running** — teardown is queued and completes in one worker run (#1293, #1313)
- **Managed-KB byte caps** — deletes now refund bytes, `totalBytes` stays equal to `storedBytes + reservedBytes`, migrated corpora settle at promotion, the reconciler can list the bucket, and late writes no longer resurrect deleted `KB#`/`DOC#`/`KBTOMB#` rows or re-ingest a deleted document (#1322, #1327, #1342, #1347, #1348)
- **Agent icon uploads were ingested as documents** and dead-lettered on managed-KB deployments (#1320)
- **Turns that named no model ran on a hard-coded id with no catalog row** and were stored at $0 — the fallback now uses the catalog's `isDefault` model; new `UnmeteredModelCall` alarm (#1278)
- **Compaction summaries and other side-channel calls failed silently on Claude 4.5+** (temperature and topP sent together) (#1330)
- **A compaction summary that hit its token ceiling fell back to raw truncation** — complete lines are now salvaged, and `maxTokens` follows the model's ceiling (#1353)
- **Parked compaction cuts waited for the paid hard-ceiling apply** because a head-of-turn save reset the gap (#1312)
- **About 43% of compaction cuts were missing from the cost ledger**, and heuristic token splits were recorded as if native (#1337)
- **`skills` tool results could be offloaded**, weakening skill adherence (#1309)
- **Memory-bound agents rebuilt every turn**, and a resumed turn could drop artifact/Office/workspace tools from the cached agent (#1297)
- **Email lookup could resolve a legacy duplicate profile** (#1263)
- **`Failed to detach context` OpenTelemetry errors** (3–5 per turn) and mis-parented Memory/DynamoDB spans (#1357)
- **Backup and restore skipped four tables and three buckets** (#1254)
- **A PlatformStack update rolled back when the runtime log group did not exist yet** (#1345)
- Accessible names on icon-only buttons on the Agents page and admin connector pages; notification bell states pass axe (#1293, #1313, #1318)

### 🔒 Security

- **Conversation text kept out of observability storage** — streamed model text no longer printed to runtime stdout (#1310), GenAI content capture redacted in OTEL logs (#1317), and MCP tool arguments/results no longer written to trace spans (#1326)
- **Web-source crawler DoS** — a second crawl for an agent returns 409, and parsing and DynamoDB calls run off the event loop (#1252)
- **Archived projects are read-only for every member**, including through `/assistants/*` (#1267)
- **Retired dead OAuth env vars** and app-api's Secrets Manager grant on an unused secret (#1253, #1255)
- 21 Dependabot alerts closed, including critical `anyio` GHSA-82r6-8w77-94w6 and a critical `astro` alert (#1268)

### ⚡ Performance

- **Native CountTokens for `global.*` profiles, off the model-call path** — accurate context breakdowns in production, and `us.*` deployments stop paying ~70 ms before each model call (#1343)
- **Memory Space content behind its own prompt-cache point** — a memory edit no longer re-writes the static system prompt (54% less cache write on the next turn); budget now in tokens (`MEMORY_INJECTION_MAX_TOKENS`) (#1299)

### ⚠️ Changed

- In-development features now default **off**; `PROJECTS_ENABLED` enables only on `true`. Policy in `CLAUDE.md` → Feature Flags (#1289)
- Assistant create/update rejects instructions over 100,000 characters with 422 (#1272)
- `PUT /memory/spaces/{id}/entries/{slug}` returns `SaveEntryResponse` (#1316)
- `CDK_COMPACTION_SUMMARY_EXTRACT_ENABLED` is no longer read; delete it if set (#1355)

### 🏗️ Infrastructure

- New `{prefix}-projects` table (`OwnerIndex`, `MemberIndex`) and `ProjectSessionIndex` GSI on sessions-metadata (#1253, #1259)
- CloudFront access logs on the SPA distribution into a 90-day bucket; `CDK_FRONTEND_ACCESS_LOGS_ENABLED=false` opts out (#1260)
- Daily retention sweep for every AgentCore Runtime log group generation; `CDK_OBSERVABILITY_RUNTIME_LOG_RETENTION_SWEEP_ENABLED=false` opts out (#1332, #1341, #1345)
- RAG documents bucket expires noncurrent versions after 35 days (#1336)
- IAM: `transcribe:StartStreamTranscriptionWebSocket` and `bedrock:CountTokens` on app-api; user-settings write on the runtime; documents-bucket read on the KB reconciler (#1250, #1316, #1325, #1348)
- `UnmeteredModelCall` alarm and dashboard widgets (#1278); ALB unhealthy-host alarm needs a sustained 20-minute window (#1319)
- New SSM parameters for the memory-spaces and skill-resources bucket names, used by backup tooling (#1254)

### 🔧 CI/CD

- `frontend-deploy.yml` and the nightly pipeline build `production` from `main` and `dev-deploy` otherwise (#1289)
- Repo-root supply-chain tests and the restore-data script tests run on every PR (#1254, #1256)
- npm pinned to 12.1.0; the lockfile-sync check uses it and fails when npm fails (#1304)

### 📦 Dependencies

- Backend: `anyio` 4.14.2 (new explicit pin), `soupsieve` 2.8.4 → 2.9.0
- Frontend: `@angular/*` 21.2.19 → 21.2.20, `vitest` / `@vitest/coverage-v8` 4.1.5 → 4.1.11, `sharp` 0.33.0 → 0.35.4
- Docs site: `astro` 7.1.3 → 7.2.8, `sharp` 0.35.3 → 0.35.4
- Load tests: `pytest` 8.4.2 → 9.0.3

### 📚 Docs

- Shared Projects user and admin guides (#1281); model retirement runbook (#1271); memory baseline decision record (#1291, #1321, #1350)

## [1.24.0] - 2026-09-22

Admins get a say over the toolset, and everyone gets a clearer view of what things cost. **Admin-managed always-on tools** pin a tool into every granted user's turn, enforced server-side and shown as locked in the picker, with no effect on deploy until an admin flags a tool. **Tool retirement** gains a staged runbook, one-way picker guards, and a replacement note plus stop date shown on five surfaces. The cost surfaces fill in: users now see their **quota limit** next to their spend, the session cost badge **counts up** each turn, and the admin cost dashboard is **tabbed** and can report **all-in platform cost from the AWS bill** (opt-in). **Unsent composer state is kept per conversation**, agents gain **per-agent citation and download controls**, and **Kimi K3** joins the catalog. Two fixes matter more than their size: the **tool-result offloader shipped in 1.23.0 had never run** and now does, and **Cognito self-signup now defaults to closed**. **A CDK deploy is required**, and in any environment that has not set `CDK_COGNITO_SELF_SIGNUP_ENABLED` this deploy closes public self-registration.

### 🚀 Added

- **Admin-managed always-on tools** — a catalog flag (`alwaysOn`, per tool or per `MCPToolEntry`) that pins a tool into every turn for users whose roles grant it. Enforced server-side at the same seam as attachment auto-enable, so the main turn, MCP App dispatch and voice compute the same toolset; it enables and never grants. An Agent that binds its own toolset is exempt; an unbound Agent is not. Gated by `ADMIN_ALWAYS_ON_TOOLS_ENABLED` (default on with a kill switch) (#1215, #1217, #1220, #1223, #1227, #1229, #1231)
- **Locked always-on tools in the user's tool picker** — `GET /tools` carries the effective lock; a stored opt-out is kept but not honoured while the pin is in force, and a preference `PUT` that contradicts a pin is normalized rather than rejected (#1226)
- **MCP server retirement** — a staged runbook (`docs/specs/mcp-server-retirement.md`) and picker guards on six surfaces: a retiring tool can be turned off but not on, and nothing is filtered out of any list (#1230)
- **Retirement replacement and stop date** — `retirementNote` (≤300 chars) and `retiresOn` (validated ISO date) on the tool record, rendered as one shared sentence across the Agent Designer, Customize → Tools, the tool detail page and the scheduled-run form. Display-only; neither reaches `toolConfig` (#1237)
- **Quota limit shown with usage** — read-only `GET /costs/quota-status` (caller-scoped, records no enforcement events), a quota progress bar on the Usage page for every period, and a quota tooltip on the composer cost counter (#1210)
- **All-in platform cost on the admin dashboard** — a daily Cost Explorer sync writes `PLATFORM#*` rows into the existing system cost rollup table, scoped to this deployment by the `Project` tag, falling back to account scope and labelling it as such. Opt-in via the `CDK_PLATFORM_COSTS_ENABLED` GitHub variable or `platformCosts.enabled` context (#1235, #1245)
- **Per-agent source citations and document download** — `showCitations` and `allowDocumentDownload` on the agent record, both default `true` with no migration. Citations off suppresses the SSE event and its persistence; the download endpoint 403s unless both are on (#1240)
- **Kimi K3** curated on `bedrock-responses`, with explicit prompt caching required per model — its default implicit caching measured 25% more expensive than no caching at all (#1212)
- **Unsent composer state kept per conversation** — text, the bound `@`-mention, unarmed queued follow-ups and attachments are saved in `localStorage` per conversation and restored on return; attachments reconcile against the server before they are trusted. Cleared on sign-out and wiped at sign-in when the owner differs (#1228)

### ✨ Improved

- **Tabbed admin cost analytics** — Model Usage, Cost Trends, Top Users and Conversations each get the full console width; the period KPIs stay pinned above the tabs (#1235)
- **The admin console takes over the sidenav** — admin navigation replaces the chat list in the sidebar, and admin pages drop the `max-w-7xl` cap, driven by `data.chrome: 'admin'` on the route (#1232)
- **Agent Composer tools as a searchable, category-grouped list** instead of a chip cloud; descriptions visible, per-tool scoping nested under its own row (#1233)
- **Session cost badge counts up** to each turn's new total; reduced motion snaps (#1234)
- **Quota warning and cost badge share one row** above the composer, and dismissing a warning holds until a higher threshold fires, across reloads and new conversations (#1243)
- **Model-family logos** (Claude, Kimi, Qwen) preferred over company marks, matched on `modelId` (#1238)
- **Context window reconciled against Strands' model table** — the catalog value wins, Strands fills an absence, and a disagreement is logged. Both the context badge and the compaction policy now read one resolver (#1221)

### 🐛 Fixed

- **The tool-result offloader never offloaded anything.** An undecorated override hid Strands' `@hook` registration, so `BoundedToolResultOffloader` published `retrieve_offloaded_content` every turn but never saw a tool result. One production session carried a 107,802-token calendar result for 15 calls, about 75% of its cost (#1239)
- **Browsing failed permanently after a sign-in handback** — the service closes the CDP socket when the automation stream is disabled, and the pool kept returning the dead socket. It now reconnects to the session the user signed into (#1208)
- **Managed-KB retrieval returned duplicate content** to both the model and the citation cards; repeated sentences within a chunk and near-duplicate chunks are now removed at answer time (#1241)
- **Managed-KB citations read "Unknown Source"** — the builder now reads `metadata["filename"]` before `source` (#1240)
- **Attaching an image or spreadsheet injected `document_read`** and re-wrote the prompt-cache prefix, sometimes flapping per microVM. The gate now classifies the turn's uploads (#1218)
- **Broken thumbnails for files with non-ASCII names** (e.g. macOS screenshots) — S3 rejected the `response-content-disposition`. A shared RFC 6266/5987 header builder now serves three call sites (#1214)
- **Changing a quota assignment's tier returned 400** (#1225)
- **Context attribution reported unstable tool token counts** on `bedrock-responses`/mantle models, where token counting is a heuristic; the split is now withheld there (#1216)
- **`prefixTokens` splits larger than the prompt they sit inside** are dropped rather than rendered (#1222)
- **A partial tool update could persist an incoherent `alwaysOn`/`enabledByDefault` pair** — patched state is now re-validated before persisting (#1231)
- **`asyncio.get_event_loop()` raised on Python 3.12** in the external-MCP tool build when no loop was running (#1213)

### 🔒 Security

- **Cognito self-signup defaults to closed**, set by `CDK_COGNITO_SELF_SIGNUP_ENABLED` (only an explicit `true` opens it). The runtime `disable_self_signup()` call is removed: CDK re-rendered the setting on every deploy, so it never held. First-boot (`AdminCreateUser`) and federated sign-in are unaffected (#1211)

### 🏗️ Infrastructure

- **New `PlatformCostSyncConstruct`** — Lambda + daily EventBridge rule (07:10 UTC) with `ce:GetCostAndUsage` / `ce:GetDimensionValues`, created only when `platformCosts.enabled` is true (#1235)
- **app-api ECS tasks now receive the service's tags** (`propagateTags: SERVICE`), so Fargate appears in tag-scoped cost queries (#1235)
- **Cognito user pool `selfSignUpEnabled` read from config** (#1211)

### 🔧 CI/CD

- **Deploy runs pushed out of the shared concurrency group are re-dispatched** — a `recover-evicted-peer` job in `platform.yml` and `backend.yml` finds a peer run cancelled before it ran any jobs and dispatches it again (#1224)
- **CSP tests** now cover the `/api/*` edge policy's `sandbox` omission and the artifact CSP parity between the edge and the render Lambda (#1219)
- **`platform.yml` forwards `CDK_PLATFORM_COSTS_ENABLED`** — the variable `config.ts` reads for platform cost sync was never passed to the CDK deploy, so setting it in GitHub had no effect (#1245)

### 📚 Docs

- **Shared Projects implementation plan** (`docs/specs/shared-projects.md`) — spec only (#1242)
- **Kaizen**: POC comment loop retired, quality vetoes waived with written triggers (#1221)

## [1.23.0] - 2026-09-20

The agent stops working in silence, and stops paying to re-read what it already knows. **Live turn narration** replaces the cycling placeholder with what the agent is actually doing — thinking, which tool is running, how long it took, and a one-line model-written summary of each tool batch — drained concurrently so "Using list_assignments" arrives *while* that tool runs rather than after it. **Document context offload** stops an attached PDF being re-sent on every turn: a digest replaces the bytes and a `document_read` tool pulls back the pages the model actually asks for, measured on a 60-page canary at a **109.1K → ~15K prefix drop**. A five-part **compaction overhaul** makes thresholds model-relative, bounds the summary at 8k tokens, parks cuts until the re-write is free, and offloads oversized tool results at intake. **Browser sign-in handover** lets the agent pause and hand the user a live, interactive browser to sign in to a site it cannot reach, then continue in the authenticated session — gated behind its own RBAC tool id and a MANAGED Chromium URL blocklist. **Response feedback** ships thumbs, retry-with-correction, implicit copy/continue signals and fleet-level attribution by config arm. Plus **.docx / .pptx / .csv / .xlsx previews** in a docked pane, **Agent Templates**, and a performance pass worth ~500ms off the pre-stream window. **A CDK deploy is required**, and operators who use the browser tool must set `CDK_BROWSER_URL_BLOCKLIST`.

### 🚀 Added

- **Browser sign-in handover (`request_user_login`)** — the agent pauses the turn and hands the user a live, interactive browser to sign in to a site it cannot reach, then continues in the authenticated session. New `browser_login_required` SSE event; the interrupt is raised by the tool itself via `ToolContext`, so the `PausedTurnSnapshot`, resume route and `PendingInterrupt` breadcrumb need no special case. While the user holds the browser the automation stream is `DISABLED` at the service, so the agent provably cannot act. Gated by `BROWSER_TAKEOVER_ENABLED` **and** its own catalog entry (`enabledByDefault: false`) (#1177, #1183)
- **Live-view viewer with no third-party code** — DCV streamed into a first-party viewer page. The event deliberately carries **no URL**: `generate_live_view_url` signs with SigV4 query auth and caps at 300s, so app-api mints one per request instead, and `assert_no_url` enforces that on the interrupt, the event and the persisted row (#1178, #1186, #1189, #1190, #1196, #1199, #1200, #1203)
- **MANAGED Chromium URL blocklist** — a per-environment hostname blocklist applied as a browser-session policy, so a human holding the browser cannot navigate to a system the agent must not act inside (#1180, #1181, #1202)
- **Document context offload** — `document_read` tool, `DocumentDigest` built at upload and persisted on `FileMetadata`, restore rehydrating stripped documents as digests, and live offload of unpinned documents once the re-write is free. Gated by `DOCUMENT_READ_ENABLED` / `DOCUMENT_OFFLOAD_ENABLED`, bucketed by `DOCUMENT_OFFLOAD_ROLLOUT_PERCENT` (#1137, #1138, #1139, #1140, #1143)
- **Per-call context ledger** — prefix split (system / tools / messages), window trims and compaction events on every `C#` cost row, surfaced through the admin cost drill-down (#1130)
- **Model-relative compaction thresholds** — floor-seeking cut with hysteresis, replacing fixed token ceilings that scaled wrong across models (#1129)
- **Bounded compaction summary + per-cut metrics** — summary capped at 8k tokens (#1131)
- **Deferred compaction apply** — cuts are parked post-turn and applied in place when the prefix re-write is free (#1132)
- **Tool-result offload at intake** — oversized tool results go to S3 with a text preview in context, `document_read` exempt (#1133)
- **Selective 1h prompt-cache TTL on the static prefix**, behind a flag and priced honestly against the 2× write premium (#1134)
- **Live turn narration (`agent_status`)** — `thinking` / `tool_start` / `tool_end` phases with Strands' own measured durations, drained concurrently with the agent stream so a status line lands while its tool is running. Deliberately no "responding" phase, and durations are live-only, never persisted (#1160, #1165)
- **Model-written tool-batch summaries (`tool_group_summary`)** — a Nova Micro side-channel task, structured like `session_title`: its own call on its own messages, so it never appends to the conversation or the cacheable prefix. Persisted as `TSUM#` rows and replayed on `GET /messages` (#1161)
- **Thinking time and turn recap** — how long the model spent thinking, and how long a finished turn took, shown in the loader's slot on the latest turn only (#1157, #1170, #1174)
- **Response feedback** — content-free thumbs on assistant messages joined to cost rows (`F#` rows), six reason buckets, and an explicit/implicit signal discriminator (#1142, #1146)
- **Retry-with-correction** — the consequence behind a thumbs down (#1148)
- **Implicit feedback signals** — copy and continue as unweighted positive signals (#1151)
- **Eval sampling** — down-thumbed turns feed AgentCore Evaluations. Opt-in at both CDK and runtime (`FEEDBACK_EVAL_SAMPLING_ENABLED`), because it sends real conversations to an AWS-managed judge (#1153)
- **Fleet-level feedback attribution** — down-thumb rate by config arm (model, tools, skills), plus a down-thumb reason split on the per-session profile (#1152, #1159)
- **File previews in a docked pane** — `.docx` and `.pptx` (uploaded or generated), `.csv` as a data grid, and `.xlsx` read server-side with openpyxl. The preview pane opens on a file the turn just created (#1119, #1121, #1122, #1123, #1136)
- **Agent Templates** — create-form prefill backed by an admin-managed template store (#1149)
- **Spreadsheet Analysis auto-enables** for a session that holds a spreadsheet, so an uploaded `.xlsx` is answerable without the user finding the toggle (#1163)
- **Turn-latency observability construct** — EMF metrics decomposing the pre-stream window into named stages (#1184, #1201)

### ✨ Improved

- **gzip on app-api JSON responses**, with SSE passed through un-buffered (#1125, #1127)
- **Spreadsheet previews show ten times the rows** and the scroller is no longer frozen (#1124)
- **Copy and thumbs reveal on response hover** rather than occupying the transcript permanently (#1179)
- **Agent-state orb** gains a halo and settles on finished turns (#1182)
- **Attachment turn guard** holds a turn's inline attachments to the AgentCore Memory event quota (#1145)

### 🐛 Fixed

- **KaTeX swallowed the prose between two currency amounts** — `$4.50 … $9.00` rendered as math. The earlier HTML-entity workaround never worked and leaked `&#36;` into generated files; both are removed (#1128, #1135)
- **A new frontend build was not actually served** — the deploy sent no `Cache-Control`, so CloudFront served the old bundle from cache. Hashed filenames do not save you when `index.html` itself is stale (#1197)
- **The system-prompt date line carried the hour**, re-writing the prompt-cache prefix every hour for the life of every session (#1126)
- **Deleted conversations were invisible to the admin cost drill-down**, so a user's costs did not reconcile (#1120)
- **`documentTokens` understated PDFs by ~14×** — `bytes/4` ignores that Bedrock dual-encodes each PDF page as an image on top of the text layer. Every analytic built on it was low by that factor (#1144)
- **`DOCUMENT_READ_ENABLED=false` left the other two paths running**, so pulling the kill switch still evicted bytes and emitted handles for a tool that was not injected (#1147)
- **ReDoS in `document_read` pattern mode** — a valid but catastrophic regex ran unbounded. Two defences: a structural `catastrophic_pattern` check that degrades to literal search, and a scan budget (#1147)
- **Synth now fails when the uploads bucket would have no CORS rule** — a truthy-but-empty origin list synthesised green with no rule at all (#1166, #1172)
- **The tool/skill lists are awaited before a chat turn is assembled**, closing a first-turn race that re-wrote the prompt-cache prefix (#1168)
- **Browser policy fixes** — MANAGED was being sent at session level (breaking every session), the policy object key was double-prefixed, and the caller needed read on the policy object (#1173, #1175, #1176, #1183)
- **`state-*` colour steps that failed AA** in light mode for file-type chips and success text (#1118, #1119)

### ⚠️ Changed

- **The browser URL blocklist ships empty and is supplied per environment.** It was hardcoded to `instructure.com`, and `platform.yml` never forwarded `CDK_BROWSER_URL_BLOCKLIST` — so the list was effectively unconfigurable through the deploy pipeline and every fork inherited one institution's policy. **Set the variable for any environment that needs a blocklist**; the synth log prints the list or warns when it is empty (#1205)
- **`list_spreadsheets` and `analyze_spreadsheet` are now seeded.** They were catalogued but never written to the tool-catalog table, so a fresh deployment could not grant them to any role (#1205)

### ⚡ Performance

- **~500ms off the pre-stream window.** The session row was read **eight times** per turn — 445ms of a 455ms stage (#1191). boto3 clients rebuilt per call cost 21ms, ~20% of the remaining warm preamble (#1198). Quota now takes session cost from the row the preamble already read (#1193)
- **Bytecode precompiled in the app-api, inference-api and Lambda images** — `uv` does not compile by default, unlike `pip`, so first-touch import was paid at runtime (#1155, #1169)
- **CountTokens bounded on the reply path**, and the model id is no longer swapped mid-call; a throttle now costs one failed request instead of a 5.8s stall (#1158)
- **Long-term memory retrieved through a bounded client**, and the session's own summary is no longer re-fetched per message (#1164)
- **Agent cache extended to four more tool families**, and spreadsheet-analysis sessions are cached by carrying `assistant_id` in the key (#1156, #1162)
- **mermaid lazy-loaded** out of the eager scripts bundle (#1119)
- **app-api and inference-api ship code root-owned**, and app-api no longer ships `/app` twice (#1167, #1171)

### 🔒 Security

- **No test reaches AWS.** 25 test cases across 6 files were making real authenticated AWS calls, hidden by fail-open error handling. An off-box socket guard now blocks them, and the quarantine is burned down — the suite also runs in half the time (#1154, #1157)

### 🏗️ Infrastructure

- **New `browser-policy-construct`** — S3-backed MANAGED Chromium policy object for browser sessions, with `ConnectBrowserLiveViewStream` granted on `*` as AWS requires (#1180, #1194)
- **New `turn-latency-observability-construct`** — EMF metrics for the decomposed pre-stream stages (#1184)
- **New `agent-templates` table** — no GSIs (#1149)
- **`connect-src` allows `data:`/`blob:` in the MCP sandbox CSP** so DCV can load its decoder (#1192)
- **The Platform Stack deploy triggers on the assets it actually deploys** (#1187)

### 📦 Dependencies

- Backend: `openpyxl` 3.1.5 (new — server-side `.xlsx` reading)
- Frontend: `docx-preview` 0.4.0, `pptx-preview` 1.0.7 (new), `echarts` stubbed via a local shim

### 🔧 CI/CD

- **Off-box socket guard** in `tests/conftest.py`, with tiktoken warmed before the guard arms (#1154, #1157)
- **Seed/catalog parity test** — every tool in `TOOL_CATALOG` must have a row in `seed_bootstrap_data.py` (#1205)

## [1.22.0] - 2026-09-14

The agent can stop guessing. **Clarifying questions** ship end to end: when a request is genuinely ambiguous the agent pauses the turn, the SPA renders a multiple-choice picker in the transcript, and the answer resumes that same tool call — surviving a page refresh. The tool worked from PR-2 but the model reached for it 4 times in 24 ambiguous requests; a measured system-prompt clause takes that to 24/24 while leaving clear requests at 0/18. On the admin side, the **cost drill-down** closes the gap between "top users by cost" and the per-session anatomy: an admin walks user → conversations → session profile with 15 diagnosis rules, a context trajectory chart and a copyable diagnostic JSON — all **content-free by construction**, enforced by a denylist test and a moto test that seeds content and proves none returns. Two silent data bugs are fixed: deleting a knowledge-base document mid-upload **permanently leaked its byte reservation**, and born-managed provisioning **mistook an established legacy agent for a new one** and stranded its corpus. And an `@`-mention now **binds the conversation** instead of borrowing one turn — measured on prod, 247 of 247 mentions started the conversation, so the borrow was paying an invisible tool-loss failure for a case that has never occurred. **No CDK deploy required.** One operator step: enable the Clarifying Questions tool in each existing environment's catalog — the seed skips a tool row that already exists.

### 🚀 Added

- **Clarifying questions (`ask_user_question`)** — the agent pauses a turn to ask structured multiple-choice questions. The interrupt is raised by the tool itself via `ToolContext` rather than a `BeforeToolCall` hook, so Strands' `_stop_for_interrupts` carries the `PausedTurnSnapshot`, the resume route and the `PendingInterrupt` breadcrumb with no special case. New `user_question_required` SSE event; gated by `ASK_USER_QUESTION_ENABLED` (default on with a kill switch) (#1100)
- **Clarifying-questions picker in the chat transcript** — renders the questions inline, always offers Other + Skip (so the model must not supply them; model-supplied duplicates are stripped server-side), and resumes the same turn by POSTing an `interrupt_responses` entry whose `response` is always an object — a null would re-raise the interrupt forever (#1102, #1105)
- **The picker survives a refresh** — pending prompts rehydrate from the `user_question` `PendingInterrupt` breadcrumb on `GET /messages`, so a reload lands back on the question instead of a dead turn (#1103)
- **System-prompt guidance that makes the tool actually fire** — appended only when `ask_user_question` is in the turn's **post-filter** effective tool list (the request's `enabled_tools` and the registered set diverge), and applied to the prompt handed to the agent, never to `self.system_prompt`, which is snapshotted for resume and hashed into the agent cache key. ~63 tokens, constant per configuration. Catalog seed flips to `enabledByDefault: True` (#1106)
- **Admin cost drill-down** — `GET /admin/costs/users/{id}/sessions` and `GET /admin/costs/sessions/{id}/profile` (scope `admin.costs`), plus `apis/shared/observability/content_policy.py`: a denylist of every content-bearing attribute on the session/cost/upload row families with three aliased allowlist projections. Unrecorded cost renders `costKnown=false`, never `$0`. No new table, no GSI operation, no feature flag (#1093)
- **15 cost diagnosis rules** — `admin/costs/diagnoses.py` encodes the classifications prior quota investigations reached by hand (prefix spiral, partial-miss heavy, over-threshold, summary over budget, prompt/`toolConfig` mutation, agent-cache bypass, attachment-heavy…), each with numeric evidence and the fix (#1093)
- **Conversations section on `/admin/users/:userId`** — period/sort controls, per-row model, tools on, context bar against the window, cost with share of the user's month, cache waste, and a severity dot for the diagnoses that fired; row links to the anatomy. Top-users table now shows email / tier / quota %, replacing a hard-coded `None` (#1094)
- **Session profile band + context trajectory chart** on `/admin/costs/sessions/:id` — messages, model calls and mix, tool calls, attachments, compactions, peak context of window, write:read ratio (each "not tracked" wherever a counter predates the session), an expandable Diagnoses list, and "Copy diagnostic JSON" meant to be handed to a model for a second opinion (#1094)
- **Content-free tool census and compaction counter** — `ToolCensusHook` tallies tool name → `{calls, errors}` per model call and the stream coordinator attaches each tally to that call's `C#` cost row as `toolCalls`; `toolCallCount`/`toolErrorCount` ride the existing session-aggregate `UpdateItem` and a monotonic `compactionCount` rides the compaction-state update (the persisted `compaction` map is last-write-wins and cannot count occurrences). Additive attributes only — no table, no index, no backfill. Gated by `COST_DIAGNOSTICS_ENABLED` (default on with a kill switch) (#1095)
- **`GET /files/{uploadId}/download`** — cookie-authed, owner-scoped, 302 to a freshly minted presigned URL with `Cache-Control: no-store`. A link to it keeps working for as long as the file does (#1101)
- **Knowledge-base storage usage bar** — new `KbUsage` (`engine`, `storedBytes`, `reservedBytes`, `cap`, `elevated`) on `DocumentsListResponse`. Managed KBs show "X of Y used" against the binding's effective cap (min of owner tier and per-KB ceiling), green/yellow/red at <75 / 75–90 / ≥90%. Best-effort: a record-read failure never breaks the documents list (#1108)

### ⚠️ Changed

- **An `@`-mention now binds the conversation instead of running one turn.** Two outcomes, no third: mentioning into an **empty** thread binds the Agent to it, exactly like launching from its card; mentioning into a thread that **has messages** opens a **new** conversation with that Agent, and the SPA says so. This reverses decision D11 on new evidence — of **247 prod mentions, 247 started the conversation** (dev: 60 of 61), so the borrow bought nothing and cost an invisible failure. The SPA now carries the binding in the `assistantId` query param and stops sending `agent_mention`; the backend still honours that flag for older clients, and `binds_conversation` gains `thread_is_empty` so a stale tab lands where a current one does. Retires the ~$0.12-per-mention prefix re-write and the history fork (#1115)
- **Send button is an up arrow**, not a paper airplane (#1114)

### 🐛 Fixed

- **A mentioned Agent silently lost its tools after the first turn.** The thread still looked like the Agent's while its tools, skills and model were gone, and nothing surfaced it — not the UI, and not the model, which cannot know its own toolset shrank. Asked for a tool it had used a moment earlier it returned `Unknown tool: create_rubric` and told the user to toggle a setting that was already correct (#1115)
- **"Continue" after a `max_tokens` truncation dropped the Agent entirely.** The SPA was already resending `rag_assistant_id` — only a `not is_continuation` guard discarded it — so a properly launched Agent finished its reply with none of its tools, skills, model or instructions. The block now runs for a continuation, with binding validation, persistence and RAG skipped (#1115)
- **Generated-document download links were dead on arrival and dead on reload.** The tool result handed the model a ~1,400-character presigned S3 URL and the model re-emitted it in prose truncated at the `?` — signature gone, `AccessDenied` (observed twice in one prod session). The card's own button was on a clock too: the signature expired an hour after the message was written. The office tools and `workspace_write` now put `upload_id` in the card payload and tell the model the card is already on screen, dropping the tool result from ~1,500 to ~330 characters **in the cacheable prefix, for the life of the session**. The SPA resolves through the new download route, recovers the upload id from a legacy `download_url`'s S3 key so persisted cards heal on render, and the global `marked` link renderer rewrites raw user-files S3 hrefs — fixing links already sitting in shipped conversations (#1101)
- **Deleting a document mid-upload leaked its byte reservation, permanently.** The request-time reservation is released on every abandon path except deletion, so each cancelled upload shaved bytes off that assistant's allowance forever — surfacing months later as "uploads stopped working", with no failure anywhere near the deletes that caused it. `soft_delete_document` now releases through `release_reservation_if_managed`, whose `settle_once` stamp makes it exactly-once against the other three paths (#1059)
- **The same delete popped five "Not found" dialogs.** The poll tolerates five consecutive 404s and the component handled `DOCUMENT_NOT_FOUND` cleanly, but the global `errorInterceptor` pops a dialog for every failed request *before* any caller's catch runs. The poll's reads now set `SUPPRESS_ERROR_TOAST`, and the loop is finally stoppable — `deleteDocument` already dropped the id from `pollingDocuments`, but that signal was display-only and the running loop never read it (#1059)
- **Born-managed provisioned over an established legacy agent.** Legacy KBs share one S3-Vectors index and never write a `KB_Record`, so an established legacy agent looked identical to a new one — its *next* upload was mistaken for a first upload, flipping retrieval to an empty managed KB and stranding the existing corpus. The record-is-`None` branch is now guarded on a cheap existing-documents probe (`Limit=1` COUNT), and fails toward legacy on any probe error (#1109)
- **The storage usage bar showed for legacy (Classic) KBs**, which are uncapped and have no denominator to show (#1110)
- **19 of 51 chat greetings wrapped to a second line** in the 616px text column, and because the greeting types out a character at a time the wrap happened in full view and pushed the composer down mid-animation. Twenty offenders rewritten shorter; a new `greeting-line-length.spec.ts` sums per-character advance widths captured from the real InterVariable woff2 (jsdom has no font metrics), tracking browser layout to within ±7px across 455 name/greeting combinations. Two of the offenders were `DEFAULT_GREETING_TEMPLATES` entries a golden spec pinned verbatim — the pin was preserving the bug (#1116)
- **Cost diagnostics crashed the scheduled-runs image** — `feature_flags` was not shipped in `Dockerfile.scheduled-runs` (#1095)

### 🔒 Security

- **Remaining log-injection sinks sanitized** — user-controlled values reaching `logger` calls in admin role pins, model icons, fine-tuning, sessions, skills (routes, service, user service), tool discovery and the inference-api chat routes now pass through `scrub_log()` (#1098)
- **Nightly workflow ref allowlist guarded by a test** — `tests/supply_chain/test_nightly_ref_allowlist.py` pins which refs the nightly build may check out (#1098)

### 📦 Dependencies

- Backend (dev): `pytest-xdist` 3.6.1 added — the suite is xdist-safe (moto mocks and hypothesis are per-worker; no test mutates shared on-disk state)

### 🔧 CI/CD

- **Backend pytest runs in parallel** — `pytest -n auto` on the PR gate fans ~3k tests across all runner cores instead of running single-threaded. `-v` dropped from `pytest.ini` (thousands of `PASSED` lines with no diagnostic value); the nightly coverage run stays serial on purpose (#1111)
- **Infra jest is transpile-only** — `isolatedModules` stops each jest worker re-type-checking the whole project, which was the dominant cost of the infra suite once backend went parallel. Type safety is preserved by a single `tsc --noEmit` step added to the infra CI job, where previously only ts-jest enforced it on PRs. Workers stay at 2 — the `--maxWorkers` bump regressed 2.5× in #1112 (#1113)

### 📚 Docs

- **Authenticated web assessment via browser takeover** — a 468-line spec for the browser-takeover surface (#1107)
- **Managed-KB specs closed out**, with `MANAGED_KB_NEW_DEFAULT` armed in dev recorded (#1104)
- **Backfill instructions corrected across all six `backfill_*.py` scripts** — give the backend venv's interpreter (a bare `python` fails on `boto3` before doing anything), and stop naming `describe-table` `ItemCount` as the verification: DynamoDB refreshes those counts roughly every six hours, so a correct backfill reads as a failure (#1098)

## [1.21.0] - 2026-09-13

Global preferences get a home. **Customize** (`/customize/{tools,skills,connectors}`) replaces the composer's settings drawer, which had been presenting durable, account-wide state as "settings for this conversation" — a user who enabled a tool to get through one question had changed the `toolConfig` of every future turn, and nothing said so. Tools and skills gain full detail pages, an MCP server's sub-tools can be switched one at a time, and `/skill-name` in the composer invokes a skill for a single message the way `@agent` already did. Chat itself stops guessing: a four-tool answer now renders as **one** card instead of five, the loading indicator states what the agent is actually doing (`Running browse_web · 4s`) from a new `agent_status` event, and each finished tool batch gets a model-written summary line off a Nova Micro side-channel that never touches the cacheable prefix. On the cost side, the tool catalog moves off a full-table Scan onto a new `EntityTypeIndex` (95 items read to return 24, before), four tenant-global catalogs gain a TTL + single-flight cache, and the per-request user-profile upsert is throttled — together roughly 24 DynamoDB writes and four uncached scans removed from every SPA first load. **Requires a CDK deploy, and a backfill must be run — see the deployment notes.** ⚠️ **This release removes the only way to select a Conversation Mode**; prod uses one (Guided Learning, ~60 sessions in the first 12 days of September).

### 🚀 Added

- **Customize hub** — `/customize/tools`, `/customize/skills` and `/customize/connectors`: search, category chips and a responsive grid over the same root services the drawer used, so no new endpoints and no new state. Connectors moved wholesale from Settings (`/settings/connectors` stays as a redirect, declared above the `settings` route so `loadChildren` cannot swallow it) (#1072, #1076)
- **Tool detail page** — `/customize/tools/:toolId` carries what a card cannot: the full description, an MCP server's tools one by one with their own switches (with a filter box above eight), the prompts and resources the server exposes, and the catalog facts behind it (#1081)
- **Skill detail page** — `/customize/skills/:skillId` renders the SKILL.md body, supporting files, composed skills and the advisory `allowed-tools` frontmatter. New `GET /skills/{id}` and `GET /skills/{id}/resources/{filename}`, access-checked by `resolve_accessible_skill_ids` — both registered **below** every `/mine` route, because `SKILL_ID_PATTERN` matches the literal `mine` (#1085)
- **Skills consolidated into one surface** — `/customize/skills` splits by a `scope` query param into **Yours** (authored at any status, plus catalog skills you turned on) and **Discover** (granted catalog skills still off). The authoring form moved to `/customize/skills/{new,:id/edit}`; the three `/my-skills` paths stay as redirects (#1089)
- **Slash commands in the composer** — typing `/web-research` invokes that skill for that message, sibling to the `@`-mention with the same menu, keyboard and rides-one-turn semantics. Scope is skills already enabled, so the system prompt, `toolConfig` and `<available_skills>` block are byte-identical whether or not a command was used — the whole cost is one line appended to the turn's user message. The composer text is the binding, so a hand-typed command and a menu pick cannot disagree (#1090)
- **`agent_status` SSE event** — `{phase, cycle, toolName?, durationMs?, ok?}` from a new `AgentStatusHook` on `BeforeModelCall` / `Before`+`AfterToolCall`, drained in `stream_coordinator` like `steering_applied` so "Using list_assignments" arrives while that tool is running. Durations come from Strands' own `AfterToolCallEvent.duration`. Deliberately no `responding` phase, and durations are live-only, never persisted. Gated by `AGENT_STATUS_ENABLED` (#1034)
- **`tool_group_summary` SSE event** — a Nova Micro side-channel turns each finished tool batch into one line ("Found the Syllabus Acknowledgment assignment in BIO 101"). Structured exactly like `session_title`: its own Bedrock call on its own messages, so it never appends to the conversation and adds nothing to the cacheable prefix. Persisted as `TSUM#` rows on the existing sessions-metadata table reusing `SessionLookupIndex` (zero new infra) and replayed on `GET /messages` as `toolSummaries`. Gated by `TOOL_SUMMARIES_ENABLED` (#1034)
- **MCP prompts and resources are discovered and stored** — `prompts/list` and `resources/list` had never been called anywhere in the stack, so two thirds of what our servers offer was invisible. Each listing is attempted independently and degrades to `supports_*=False`; "offers nothing" and "we could not ask" are recorded as different facts (#1035, #1037)
- **Try an MCP prompt** — `prompts/get` is now callable from the tool detail page: a field per argument, Compose, the server's composition rendered inline with copy. `MCPPromptArgument` gained `required` and `description`, which `_prompt_entries` had been flattening away (#1087)
- **Refresh a tool's capabilities from the admin tool list** — `POST /admin/tools/{id}/capabilities/refresh` existed and nothing in the frontend called it, so a snapshot was written once by hand and never rewritten. In dev, two servers still reported `supportsPrompts=true` with zero prompts eleven hours after gaining their first (#1062)
- **Scoped tool ids on Agent tool bindings** — `binding.ref` accepts `server/tool`, so the Rubric Builder agent can carry 7 of `canvas_faculty`'s 44 instead of all of them, dropping ~13.2k of tool definitions in the cacheable prefix to ~1.8k. `can_access_tool` now base-collapses a scoped ref like its sibling `filter_requested_tools` already did (#1047)
- **Model picker refactor** — new `shortDescription` on the managed model (80-char cap on write, permissive on read), an Effort submenu driven entirely by the model's declared `effort`/`reasoning_effort` spec, a More models submenu, and vendor icons via `iconSlug` or an S3 upload under `models/{id}/icons/{digest}.{ext}` (#1066, #1077)
- **GPT-6 Astra** (`us.openai.gpt-6-astra`) registered at the Geo CRIS Short Context card — $11.00 in / $13.75 cache-write / $1.10 cache-read / $55.00 out per MTok, `maxInputTokens` 272,000, `maxOutputTokens` 128,000 (#1055)
- **Knowledge base chunk inspector** — `GET /assistants/{id}/documents/{doc}/chunks`, owner/editor only, shows what the managed backend actually extracted. Full untruncated chunk text (the 500-char citation excerpt is exactly why the citation trace cannot serve this), `equals` on `document_id` never a prefix operator, plus a post-filter on top of the backend filter (#1057)
- **Born-managed knowledge bases** — `MANAGED_KB_NEW_DEFAULT` was a no-op: no backend code read it and the app-api Lambda never received it. Now wired end to end; a newly finalized agent provisions its KB through the proven migration worker. **Ships dark** (flag default off) (#1027)
- **Fine-tuning checkpoint + resume** — `resolve_save_steps` scales the interval to the run's own step count targeting ~10 checkpoints, SageMaker mirrors via `CheckpointConfig`, and a restarted attempt resumes. Previously `save_strategy="no"` meant a spot interruption or a `MaxRuntimeInSeconds` kill produced nothing at all for the money already spent (#1024)
- **Opt-in managed spot training** — roughly a 65% discount. Refused at submit when `checkpointing=false`: simulated at a 0.15/hr hazard, a 48h job costs ~3,200 billed hours without checkpointing and ~18 with it. Off by default (#1025)
- **`agentcore-runtime-active-sessions` alarm** — Runtime bills memory for a session's whole lifetime and AWS exposes no API to terminate one, so session accumulation is the leading indicator. Tunable via `CDK_OBSERVABILITY_AGENTCORE_ACTIVE_SESSION_THRESHOLD` (#1051, #1058)
- **Time-of-day greetings** — twenty new greetings bucketed morning/afternoon/evening/night, pooled *with* the existing five rather than replacing them, read off the viewer's own clock once at resolve time. Rebrandable via optional `timeOfDayGreetings` / `timeOfDayFallbackGreetings` (#1096)
- **Cycling discovery hints in the empty composer** — `@` and `/` are the two shortcuts nothing on the page advertises. An `aria-hidden` overlay over a transparent-but-present native placeholder, so assistive tech reads one stable string; stops after three passes, settles on the first keystroke, and honours `prefers-reduced-motion` by not rotating at all (#1096)
- **Agent governance on the assistant indicator** — a lock glyph and a menu listing what the bound Agent fixes, closing with "Your own choices in Customize don't apply in this conversation" (#1075)
- **Side nav restructured** to New Session → Agents → Artifacts, all painting at once. Assistants comes out (the route and explainer stay); the "New" badge comes off Agents; Artifacts takes the freed slot (#1063)
- **`backfill_tool_catalog_index.py`** — stamps `GSI5PK`/`GSI5SK` on tool rows written before they existed. Dry-run by default, idempotent, guarded by `attribute_not_exists(GSI5PK)` (#1069)
- **Release gate on pending backfills** — `scripts/release/check-pending-backfills.mjs` plus `.github/workflows/pending-backfills.yml` fail any PR into `main` that adds a `backend/scripts/backfill_*.py` not named in `RELEASE_NOTES.md` (#1070)

### ✨ Improved

- **A multi-tool answer is one card, not five.** `AssistantMessageComponent` takes a *run* of messages and flattens it into one block stream; a tool group spans message boundaries and only text or reasoning breaks it. Bedrock's tool results arrive as USER-role messages carrying nothing but `toolResult` blocks — they render at zero height but sat between every pair of assistant messages, and are now guarded by `isProtocolScaffolding`. The rail also stays *collapsed* while tools run, where it used to force itself open on any pending call (#1034)
- **The loading indicator says what is true.** Twenty invented phrases ("Pondering", "Consulting the archives") are replaced by two states read from `agent_status` — `Thinking 12s` and `Running browse_web 4s` — with the tool's own identifier as the label, distinct in colour from the amber `model_retry` notice (#1040)
- **Tools drawer drill-down, search and category grouping**, plus OAuth connection state on each tool, before the drawer was retired (#1030, #1032, #1033)
- **Readable tool descriptions** — a tool's summary with its docstring on demand, rather than the raw identifier (#1038)
- **Connector edits no longer require a credential rotation.** `update_provider` treated any non-None `oauth_discovery_url` as a discovery change, and the edit form round-trips it on every save — so changing scopes, display name, icon or enabled state was rejected with "Discovery config can only be updated together with a credential rotation", which the admin could not comply with because the client secret is never readable back. The guard now compares against the stored record (#1029)
- **Admin cost surface** — cache-read is now a per-model input rather than a hardcoded `input * 0.1`; Fable 5.1 reads at 0.025× and Grok 4.6 at 0.25×, both live on Bedrock today. Rate provenance corrected: per-model AWS model cards are authoritative for Claude, Nova and the OpenAI/Mantle family, the Price List API for xAI, Google and AgentCore (#1049)
- **Buttons settle on one radius.** `rounded-2xl` app-wide — 45 off-token primary buttons, 3 more where radius and fill were not adjacent in the class string, 6 dialog secondary buttons and the shared `ConfirmationDialog` pair (#1080, #1091)

### 🐛 Fixed

- **Loading a conversation page logged blocked mixed content.** `GET /api/agents/` produced Starlette's own `redirect_slashes` 307 to `http://api.<domain>/agents` — the internal ALB hostname, over plain HTTP, with `/api` stripped. The browser blocks it, the caller silently gets nothing, the ALB hostname leaks into a page the user can read, and a client that followed it would land where the `__Host-` BFF cookies are not sent. CloudFront now sets `x-forwarded-prefix: /api` unconditionally and `ProxiedRedirectMiddleware` puts the public URL back. Not specific to `/agents` — `/models/`, `/files/` and `/auth/login/` did the same (#1074)
- **The agent designer's preview silently dropped tool calls.** Measured on dev: one requested `upload_course_file` produced ~316 attempts and **zero** invocations of the backing Lambda. The cause was a divergent SSE consumer, not a divergent dispatch path — `PreviewChatService` implemented 9 of ~27 events and every callback is invoked with `?.`, so an unimplemented handler dropped its event in total silence, including `oauth_required` and `tool_approval_required`, the two that gate dispatch. The fork is deleted; both preview surfaces now run on the main chat's services (#1060)
- **Conversation Mode silently stopped applying after a reload.** The session page hydrates the active mode twice on load, and the provisional call claimed the session id, so the clobber guard rejected the real hydration — while the stored preference still said the mode was on. The provisional call now passes `claim:false` (#1079)
- **Fine-tuning inference had never worked from the deployed app.** Batch Transform is two APIs and the task role was granted the job actions but not `sagemaker:CreateModel`, so every inference job died at step one with `AccessDeniedException`. Invisible from a developer machine: CloudTrail shows every successful `CreateModel` in dev was a human's SSO credentials running app-api locally. The ARN is `model/model-<prefix>-*` — the literal `model-` sits ahead of the prefix, so a pattern written to match the training-job ARNs looks correct and denies every call (#1023)
- **Three of five VLM catalog models could not train on their own defaults.** SmolVLM-Instruct spends 1377 tokens on a single image against a `context_length` of 1024, so truncation cut the image placeholder run to 891 and the processor rejected the batch. The trainer now renders a sample untruncated, raises the context length to fit, and logs the adjustment; defaults are raised too, so measurement stays a safety net (#1015)
- **A fresh deployment would have listed zero tools.** `seed_bootstrap_data.py` hand-builds its tool item instead of calling `ToolDefinition.to_dynamo_item`, so it wrote no `GSI5PK` — and once the catalog read moved to a sparse index, a newly bootstrapped fork or environment would have listed nothing, with no error anywhere (#1070)
- **`/users/me/settings` was read twice per load**, ~280ms apart and sequentially, so a single-flight guard would not have caught it. `getSettings()` memoizes the promise; a rejected read is deliberately not cached (#1067)
- **Nightly Build & Test failed seven consecutive nights.** Under `--coverage`, @angular/build bundles each spec into a flattened chunk emitted at the **project root**, so `import.meta.url` moves with it and every `resolve(SPEC_DIR, '..')` silently changed meaning. New `src/testing/project-root.ts` walks up from `process.cwd()` to the directory holding `angular.json`; the coverage build now also runs on PR CI, where it had been invisible (#1048)
- **The `agentcore-runtime-active-sessions` alarm fired on every load test.** Validated against 7 days of prod data it would have fired three times in three nights, all planned load tests peaking at 241, 608 and 1404 — and no threshold separates them, since load tests still trip it at 500 while the #338 reaper regression this alarm exists to catch sustained only ~99. Duration does: 75 over 60 minutes fires on neither the load tests nor a burst (#1058)
- The tool summary no longer eats the closing quote (#1039); the tool row's hover highlight runs the full drawer width (#1042); the tool rail's hover is scoped to the rail (#1043); the prose margin under the tool batch summary is dropped (#1044)

### ⚠️ Changed

- **Breaking (UX): the composer settings drawer is deleted, and with it the only way to select a Conversation Mode.** Skills and Tools moved to Customize, model and inference params moved to the composer's model picker, and the Conversation Mode picker that replaced the drawer's control was **parked before release** (#1088) pending user feedback on its placement. Prod carries one enabled mode — Guided Learning, a Socratic tutoring prompt — with use accelerating: 1 session in July, 20 in August, 60 in the first 12 days of September. The backend is untouched: `SystemPromptsService`, `GET /system-prompts/`, `selected_prompt_id` on `SessionPreferences` and the admin CRUD all still work, so restoring the control is a revert rather than a rebuild. **Take this regression knowingly or restore `ConversationModePickerComponent` before deploying** (#1073, #1079, #1088)
- **Breaking (route):** `/settings/connectors` and the three `/my-skills` paths are now redirects, not pages. Bookmarks and the schedules page's deep link continue to work (#1076, #1089)
- **`last_login_at` is accurate to within a window rather than to the last request** — default 5 minutes, tunable via `USER_SYNC_THROTTLE_SECONDS`. A brand-new user is unaffected: with no entry recorded the first request always claims the sync (#1065)
- **`dark:text-primary-400` and `bg-primary-50|100|200` are banned as text and tint-fill tokens.** The `primary` scale is generated from #0033a0 by lightness offset alone and keeps full chroma, so `primary-50` resolves to rgb(118,179,255) — a saturated mid-blue, not a wash. Use `text-primary-accessible dark:text-primary-accessible-dark` and neutral surfaces. The `state-*` scales *are* real tints, which is why the pattern looked safe by analogy (#1082, #1091)
- `ProxiedRedirectMiddleware` now rewrites app-generated redirects on the public URL; a fork terminating TLS elsewhere should confirm its edge sets `x-forwarded-prefix` (#1074)

### 🔒 Security

- **An Agent could no longer smuggle a whole MCP server through a narrow binding.** Binding `canvas_faculty` loaded all 44 of its tools including `grade_submission` and `delete_rubric`, held back only by wording in the agent's system prompt — a fence for ordinary use and none at all against a determined one. Scoped binding refs make the restriction structural (#1047)
- **The chunk inspector's document filter is `equals`, never a prefix operator** — a prefix match for `DOC-1` also admits `DOC-10`, so the operator choice *is* the isolation boundary between two owners' documents, not a query-tuning detail. A post-filter backs it up (#1057)

### ⚡ Performance

- **The tool catalog is listed by Query, not Scan.** The `app-roles` table is shared — tools, skills, roles, role grants, JWT mappings and one preferences row **per user** — so the read's cost grew with enrollment rather than with the number of tools: 95 items read to return 24 on dev, 17 of them per-user rows. The Query reads 24 to return 24 and stays flat as the campus grows. Two fallbacks, because an empty catalog means every user loses every tool: a missing index falls back to Scan, and a *zero* result is treated as suspect and re-read via Scan, logging an ERROR that names the backfill script (#1069, #1071)
- **Four tenant-global catalogs are TTL-cached with single flight** — models, tools, system prompts and connectors, three of which were full table scans, none cached. Single flight is the half that matters: with a cold cache 300 simultaneous sign-ins would otherwise issue 300 concurrent scans, exactly when the burst lands. The scans also move onto `asyncio.to_thread`; they were blocking boto3 calls made from `async def`, stalling the whole event loop. 60s TTL via `CONFIG_CACHE_TTL_SECONDS`. Entries hold **raw items** and callers re-parse, deliberately — `hydrate_model_roles` mutates what it is handed, and caching parsed objects would let an admin write display-only `allowedAppRoles` onto instances then served to every user (#1068)
- **The per-request user-profile upsert is throttled.** `get_current_user_from_session` fired `sync_user_from_jwt` on every authenticated request — a GetItem plus a PutItem rewriting the whole row and its GSI projections — so one SPA first load of 12 API calls issued 24 DynamoDB operations against one item, all writing identical values except `last_login_at`. The claim is recorded *before* the sync runs, because those 12 requests overlap. Also fixes a latent GC hazard: the dispatched task was unreferenced, and the loop holds only a weak reference to a bare `create_task` (#1065)

### 🏗️ Infrastructure

- **New `EntityTypeIndex` on the existing `{prefix}-app-roles` table** (`GSI5PK=ENTITY#{type}`, `GSI5SK=` the item's own PK, `ProjectionType.ALL`). Deliberately generic rather than TOOL-only: `list_roles` and the skills catalog scan the same table for the same reason, and one GSI per `UpdateTable` means a second entity type would otherwise need its own release. Sparse by construction — adding it changes nothing until rows are stamped. **Exactly one GSI operation on one existing table; `gsi-inventory.json` reflects it and the release guard passes** (#1069)
- **`sagemaker:CreateModel`** granted to the app-api task role under a new `SageMakerModelManagement` statement scoped to `model/model-{prefix}-*` — its own statement, because a pattern matching the training-job ARNs denies every call (#1023)
- **CloudFront sets `x-forwarded-prefix: /api`** unconditionally on the `/api/*` behaviour, so a viewer-supplied header is overwritten rather than passed through (#1074)
- **New `agentcore-runtime-active-sessions` alarm** on `ActiveSessionCount`/`AgentCore.Runtime`, threshold 75 over 12 evaluation periods (60 minutes). Net +1 alarm for a fork that configures nothing (#1051, #1058)
- **`MANAGED_KB_NEW_DEFAULT`** threaded into the app-api environment as an explicit `'false'` rather than omitted (#1027)

### 🔧 CI/CD

- New `pending-backfills.yml` — fails any PR into `main` adding a `backfill_*.py` script not named in `RELEASE_NOTES.md` (#1070)
- `tests.yml` gains a `run_frontend_coverage` input and a `Test frontend (coverage build)` job; `ci.yml` sets it true, so the coverage build that had been failing only in the nightly is now visible on every PR (#1048)
- New job-level `CDK_OBSERVABILITY_AGENTCORE_ACTIVE_SESSION_THRESHOLD` in `platform.yml`, plumbed through `load-env.sh` (#1051)

### 📦 Dependencies

- Backend: new `[tool.uv] constraint-dependencies = ["mcp<2"]`. `mcp` reaches us only through `strands-agents`, which declares `mcp>=1.23.0,<2.2` — the only thing holding us on 1.x today is that `mcp` 2.x needs `idna>=3.18` while we pin `idna==3.15` for an unrelated Dependabot alert, so a routine security bump would quietly unblock a major crossing nobody chose. The crossing lands under `integrations/mcp_apps.py`, which reaches through a Strands internal into an MCP SDK class, and the failure there is silent — App frame headers degrade to a generic glyph rather than raising. The constraint bounds the version without adding `mcp` to our dependency metadata (#1050)

### 📚 Docs

- `docs/specs/customize-surface.md` — the epic's spec, closed out (#1072, #1080)
- `docs/specs/skill-slash-commands.md` (#1090)
- `docs/specs/canvas-rubric-agent.md` — design plus four recorded upstream blockers, chief among them that `create_rubric` drops rating `long_description`, which is exactly where a descriptor lives: a rubric would land in Canvas structurally correct and completely empty while appearing to succeed (#1028, #1041)
- Weekly kaizen research and review-prep for 2026-09-11; the verified blockers on the AgentCore S3 Files mount; conversation-branching Phase-1 spike findings; the GPT-6 Astra context-tier decision; a `probe_bedrock_cache_point_support.py` script and the answer it produced (#1045, #1046, #1052, #1053, #1054)
- `src/branding/README.md` and the Tailwind skill: stale Tailwind-blue guidance replaced with the brand tokens (#1084)

## [1.20.0] - 2026-09-09

Two new capabilities and one measurement that changes how the platform should be scaled. `browse_web` drives a real Chrome browser in the AgentCore Browser sandbox with a live view the user can watch, and fine-tuning gains a fourth task type — **generative VLMs**, LoRA-adapted over a 4-bit base, so a model can *write* an answer about an image instead of only classifying it. Alongside them, a load-testing harness establishes that the campus-scale ceiling is the **Bedrock TPM quota, not compute**: a representative production turn costs ~26,700 quota-counted tokens against the ~1,920 a naive load profile assumes, so a single 300-student class exceeds the default 6,000,000 TPM quota. MCP Apps get the end of a three-part chain that made every button in an embedded App fail silently after a reload, including the discovery that **AgentCore Runtime rewrites any non-2xx container response to a generic 424 and discards the body**. A managed-KB dead-letter reconciler closes the case where a document is indexed and retrievable in Bedrock but can never be cited. **Requires a CDK deploy**, and three defaults change for a fork that configures nothing — app-api Fargate sizing, the Bedrock quota alarm, and a new nightly Lambda.

### 🚀 Added

- **`browse_web`** — nine-action browser tool (`navigate`, `extract_text`, `extract_links`, `click`, `type`, `evaluate`, `screenshot`, `live_view`, `close`) driving Chrome in the AgentCore Browser sandbox over a hand-rolled CDP client on the SigV4-signed WebSocket. No new dependency: `websockets` was already in the image. Seeded **disabled by default**; the session id persists on `agent.state` so a rebuilt agent reconnects instead of starting a second billed browser. **Requires a Seed Bootstrap Data run to appear in the catalog** (#1010)
- **Generative VLM fine-tuning** — new `image-text-to-text` task type training a LoRA adapter over a 4-bit NF4-quantised base, with five catalog models (SmolVLM-Instruct 2.2B, LLaVA-1.5-7B, LLaVA-1.6-Mistral-7B, Qwen2.5-VL-7B-Instruct, LLaVA-1.6-34B). Loss is masked to the response span; the artifact is an adapter, not a model. Pre-flight now accepts any Hub checkpoint tagged `image-text-to-text` (#1014)
- **Managed-KB dead-letter document reconciler** — nightly Lambda (`cron(0 9 * * ? *)`) that finds documents left non-terminal by an exhausted Lambda async retry, re-probes Bedrock, and marks them `complete` (only after a filtered retrievability check), `failed`, or re-ingests from S3. **Report-only unless `CDK_MANAGED_KB_DOC_RECONCILER_ARMED` is explicitly truthy**; armed runs are capped at 25 corrections per night. Five new `{prefix}/ManagedKb` metrics (#1007, #1008, #1018)
- **Load-testing harness** — Locust suite at `tests/load/` with real Cognito Hosted-UI login and client-side SSE instrumentation (time-to-first-token and full-turn metrics, since ALB `TargetResponseTime` cannot complete until a stream closes), a classroom-burst load shape, a per-user credential pool that refuses to start under-provisioned, `scripts/load-test/` Cognito provisioning, and `watch-tpm.sh` for live Bedrock quota headroom (#1020)
- **Run-by-this-App actions chip** on the MCP App frame — app-initiated tool calls now surface on the frame that ran them as `3 actions · 1 failed`, with successes collapsed into one summary line, replacing the wall of standalone "RAN BY APP" cards (#1002)
- **`Managed` / `Classic` engine badge** on the Uploaded Documents panel, plus one INFO line per retrieval naming the engine (#1006)

### ✨ Improved

- **MCP App frames survive leaving and returning to a conversation.** The UI-resource registry is keyed per conversation and no longer reset on route change, so an App renders as an App on the second visit instead of degrading to a plain tool card until a hard refresh. Apps produced by a background stream are also retained (#1000)
- **An MCP server shipping a new App version now reaches existing conversations.** A stored `UIRES#` row is revalidated against the server after an app-initiated tool call, so the platform stops being the durable store of record for a resource the server owns. Refreshed shells land on the next page load (#1003)
- **An App that saves state on teardown now gets to.** `McpAppBridge.dispose()` waits up to 1500ms for the View's ack instead of removing the listener in the same tick, and a new `McpAppTeardownService` fires teardown on conversation change while the iframe is still alive (#1003)
- **Managed-KB document status reads `Processing` → `Ready`** instead of showing the literal "Uploading" for the entire indexing wait; legacy KBs keep their finer-grained vocabulary (#1006)
- **Per-environment app-api Fargate sizing** via `CDK_APP_API_CPU`, `CDK_APP_API_MEMORY`, `CDK_APP_API_DESIRED_COUNT`, `CDK_APP_API_MAX_CAPACITY`. The loader now reads the **flat** dotted context key CDK actually sets, so a `--context appApi.cpu=…` override is no longer accepted and discarded (#1020)

### 🐛 Fixed

- **Every button in an embedded MCP App failed silently after a page reload**, showing the MCP server's own "isn't connected yet" text. An app-initiated `tools/call` bypasses the agent's tool loop, so Strands never raises `BeforeToolCallEvent` and `OAuthConsentHook` — the only thing that warms `oauth_token_cache` — never ran. The request went out with no `Authorization` header at all, and because no 401 came back the existing 401-triggered recovery never fired either. The token is now resolved before dispatch, and a consent requirement raises 409 (never 401, which the SPA treats as an expired BFF session) (#1001)
- **A consent-required App tool call rendered "Received error (424) from runtime. Please check your CloudWatch logs."** AgentCore Runtime rewrites **any** non-2xx container response to a generic 424 and discards the body, so both the status and the message were destroyed before app-api saw them. Errors now cross the boundary as HTTP 200 plus an `appToolError` envelope, which app-api unwraps back to the real status. An unlisted or malformed status collapses to 502 rather than letting upstream pick, and an enveloped error persists no provenance card (#1009)
- **The restored consent message still didn't reach the toast.** app-api returned `{"error": "<string>"}`, but `ErrorService` looks for a top-level string `detail`, an *object*-valued `error` carrying `.detail`/`.message`, or a top-level string `message` — a string-valued `error` matches none of the three. The body now carries `detail` alongside `error`; AgentCore's own 424 body had been rendering for exactly the reason the useful text was not (#1013)
- **A managed KB gave wrong answers from correctly-retrieved documents** — a Major-Core course reported as an elective, three of four emphasis areas invented. `MAX_CONTEXT_CHARS = 2000` was shared "for parity", but Bedrock's chunks are roughly 3x larger than Docling's and the cap truncates per accumulated chunk, so a requested `top_k=5` silently became **top_k=1 at the model** and the dropped neighbours carried the section header. Managed KBs now resolve an 8,000-character cap via `resolve_context_cap`; legacy is unchanged (#997)
- **Retrieval could serve chunks whose parent document status was never verified, including deleted content.** `_filter_vectors_by_document_status` opened with `if not doc_ids: return vectors`, so a non-empty batch in which every chunk resolved to an empty `document_id` bypassed the DynamoDB status check entirely rather than failing closed like every other unprovable branch. Now returns `[]` and emits `KbStatusFilterFailClosed` (#998)
- **The `bedrock-tpm-quota-usage` alarm was effectively a "is anyone using the product?" detector** — above threshold for 195 of 197 datapoints over 24 hours and 205 state transitions in six days, burying every genuine alert on the SNS topic. It compared the absolute-token-count metric `EstimatedTPMQuotaUsage` against a literal `80` as though it were a percentage, and read the account-wide roll-up, which has no single denominator because Bedrock quotas are per model and per inference profile. Replaced by one opt-in alarm per configured model (#1016)
- **Voice Mode would have silently switched off** on the `strands-agents` 1.55.0 upgrade. The Nova Sonic provider moved from `strands.experimental.bidi.models.nova_sonic.BidiNovaSonicModel` to `strands.experimental.bidi.models.bedrock.BedrockNovaSonicModel` — a rename this repo swallows, because `voice_agent.py` imports the provider inside `except ImportError: BIDI_AVAILABLE = False`. Not mentioned in the upstream release notes (#1012)

### 🔒 Security

- **Sandbox escape in the Calculator tool's expression allowlist** (`strands-agents-tools` 0.8.6 → 0.8.8). A string literal is normally rejected because a string reaching `sympify` gets re-parsed outside the restricted namespace, but the allowlist trusted one as a positional argument to `Symbol`/`symbols`/`Rational`/`Integer`/`Float` — and checked **only the positional argument, ignoring keyword arguments**. `symbols('...', cls=N)` therefore rerouted the string through `sympify` anyway. Upstream now trusts a string positional only when every keyword is a boolean assumption flag, and treats `**kwargs` unpacking as untrusted. The tool is registered on the default agent and seeded `enabledByDefault: True`, so the exposure was live rather than theoretical. No CVE or GHSA identifier was issued (#1011)

### ⚠️ Changed

- **Breaking (cost):** default app-api Fargate sizing rises from 512 CPU / 1024 MiB to **1024 CPU / 2048 MiB** per task, at 2 tasks. A fork that sets nothing gets roughly double the app-api compute bill on the next platform deploy; set `CDK_APP_API_CPU=512` and `CDK_APP_API_MEMORY=1024` to keep the old sizing. cpu/memory must remain a valid Fargate pair or the deploy fails rather than falling back (#1020)
- **The account-wide `{prefix}-bedrock-tpm-quota-usage` alarm is deleted** and replaced by `{prefix}-bedrock-tpm-quota-usage-<model-slug>`, one per entry in the new `CDK_OBSERVABILITY_BEDROCK_TPM_QUOTAS` map. **A fork that configures nothing gets zero quota alarms** — the noise stops, and the leading indicator for quota pressure is opt-in. `bedrock-invocation-throttles` remains as the no-configuration backstop (#1016)
- **`McpAppBridge.dispose()` returns `Promise<void>`** and takes an optional grace-period argument, and keeps serving inbound messages for up to 1500ms after teardown is requested. Relevant only to forks that have extended this class (#1003)
- Fine-tuning script packaging moved from a single `scripts/sourcedir.tar.gz` to per-family `scripts/sourcedir-{text,vision,vlm}.tar.gz`, because `bitsandbytes==0.50.2` requires torch ≥ 2.4 and the text DLC is torch 2.1 — one shared requirements file would have broken dependency installation for every existing text job. The old object is orphaned, not read, and can be deleted by hand (#1014)

### 🏗️ Infrastructure

- New `KbDocumentReconcilerLambda` (ARM64, 15 min, 512 MB) sharing the existing byte-stable kb-migration image asset, its role and log group, an EventBridge rule `KbDocumentReconcilerSchedule` at `cron(0 9 * * ? *)`, and SSM parameter `/{prefix}/kb-migration/document-reconciler-function-name`. IAM is `assistantsTable` read/write, `documentsBucket` read-only, plus the `ManagedKbDirectIngestion` and `ManagedKbRetrieve` grants — deliberately **not** provisioning rights and **not** `iam:PassRole`. No new table and **no GSI operation on any existing table**. The construct is instantiated unconditionally, so **the Lambda and the enabled nightly rule are created regardless of every `managedKb` flag** (#1008)
- Per-model Bedrock quota alarms replace one account-wide alarm; net resource change is **−1** for a fork that configures nothing. New `parseModelQuotaMapEnv` accepts a quote-free `modelId=quota,…` form, which is the recommended one because `deploy.sh` runs `eval npx cdk synth` and `eval` strips quotes (#1016)
- `infrastructure/cdk.context.json` added to the `platform.yml` push-paths filter — a sizing edit there previously triggered no deploy (#1020)

### 🔧 CI/CD

- New `CDK_MANAGED_KB_DOC_RECONCILER_ARMED` forwarded from `vars.*` in the platform deploy job's **job-level** `env:`. Without it the flag was threaded through `load-env.sh` and `config.ts` but could never be set from a GitHub Variable — the silent-accept-then-ignore failure the observability guidance warns about (#1018)
- New job-level `CDK_OBSERVABILITY_BEDROCK_TPM_QUOTA_PERCENT` and `CDK_OBSERVABILITY_BEDROCK_TPM_QUOTAS` (#1016)
- New job-level `CDK_APP_API_CPU`, `CDK_APP_API_MEMORY`, `CDK_APP_API_DESIRED_COUNT`, `CDK_APP_API_MAX_CAPACITY`; `nightly-deploy-pipeline.yml` pins 512/1024/2/4 literally so a production sizing bump never inflates an ephemeral nightly stack (#1020)
- New `Test load suite (pytest)` job on every PR into `develop`/`main`, plus `locust --list` on both locustfiles — the load suite encodes the `/chat/stream` payload and SSE event names, so renaming a stream event fails CI instead of silently producing a load test that reports every turn as never finishing (#1020)
- `deploy-image-lambda-one.sh` and `backend.yml` gain a `kb-migration-document-reconciler` case (#1008)
- `shellcheck` 0.9.0 and `actionlint` 1.7.12 added to the dev container and its `HEALTHCHECK`. Not yet run by CI; an existing long-lived container reports unhealthy until rebuilt (#1020)

### 📦 Dependencies

- Backend: `strands-agents` 1.51.0 → 1.55.0, `strands-agents-tools` 0.8.6 → 0.8.8. Transitively `aws-sdk-bedrock-runtime` 0.5.0 → 0.11.0, `smithy-core` 0.4.0 → 0.8.1, `smithy-aws-core` 0.5.0 → 0.11.0. `boto3`/`botocore` deliberately unchanged at 1.43.68
- Fine-tuning (VLM training image only, via `requirements-vlm.txt`): `peft` 0.20.0, `bitsandbytes` 0.50.2, `pillow` 12.3.0
- Load suite (isolated uv project, not in the backend image): `locust` 2.46.4

### 📚 Docs

- `docs-site` fine-tuning page documents the generative task, the `vlm` DLC family, per-family script packaging, and replaces the paragraph stating generative VLMs are not supported with a section on why they are LoRA-adapted rather than fully fine-tuned (#1014)
- Managed-KB HANDOFF records task 16.2 as understood-with-no-code-fix: a managed KB retrieves from an image-only PDF where legacy returns nothing, but the vision model flattens a 2-D column layout, so per-column answers are confidently wrong — and the 16.1 cap increase does not rescue it at any cap, because more context cannot restore a coordinate never captured (#1017)

## [1.19.1] - 2026-09-07

A patch release. Two MCP Apps defects made an App look broken while the tool behind it had really run: an app-initiated `tools/call` relayed an empty result back to the iframe, and a call made between turns hit a torn-down MCP session and came back as a 502. Both are fixed at the dispatch boundary. The artifact library listing now serves from `UserArtifactsIndex` instead of the base table, which retires the ~3x read amplification and the per-request in-memory sort. **No CDK deploy and no infrastructure change** — but the index that 1.19.0 shipped as groundwork is now on the read path, so its backfill has moved from optional to **required before deploying**.

### ⚡ Performance

- **The artifact library listing reads `UserArtifactsIndex`.** `list_for_user` queries the index (`GSI2PK=USER#{uid}`, `GSI2SK` descending) rather than the base table. HEAD and version rows share a base partition, so the old Query scanned roughly 3x the rows it returned and then date-sorted them in memory; only HEAD rows carry the GSI2 keys, so the index holds one row per artifact already newest-first. Ordering now comes from the store instead of being recomputed per request. The response still returns the whole library in one payload, paging the index internally (#989)

### 🐛 Fixed

- **App-initiated `tools/call` returned empty content to the iframe.** `_serialize_content` read the result with `getattr`, but Strands' `MCPToolResult` extends `ToolResult`, a `TypedDict` — so `call_tool_sync` returns a plain dict at runtime and the attribute lookup found nothing. The failure was silent end to end: app-api returned 200, inference-api returned 200, and the MCP server had really run the tool, so a write took effect while the App received nothing to render. Any MCP App that re-reads state after an edit appeared frozen (#993)
- **App-initiated tool calls between turns failed with an intermittent 502.** A call arriving after a turn ended resolved to a cached agent whose MCP client sessions Strands had already torn down, raising `MCPClientInitializationError` — which surfaced as `AppToolCallError(502)` in the App. It looked intermittent because a call made while the turn was still streaming found the session alive. The client is now reconnected for the duration of the call and left as it was found; a session already live belongs to an in-flight turn and is used as-is, never stopped, and overlapping calls against the same client share one revived session through a refcount (#994)

### ⚠️ Changed

- **`backfill_artifact_user_index_keys.py` now stamps undated rows instead of reporting them.** A HEAD row with no `updated_at` was previously counted and named but left unstamped, on the grounds that a fabricated timestamp would sort wrongly forever. With the index on the read path that choice would drop the artifact from a sparse index — and from its owner's library — silently and permanently. Such a row is now stamped with an empty timestamp segment (`ARTIFACT##{aid}`), which sorts below every real timestamp and so reads last, exactly where the previous in-memory sort put it. **Re-run the script if you ran the 1.19.0 version and it reported any undated rows** (#989)

## [1.19.0] - 2026-09-06

A correctness release for interrupted turns, plus the share inbox coming out of the dark. Two separate defects made a conversation misreport its own history: a completed response could be labelled **"Response interrupted"** with a Continue button, and an interrupted one could show the model-directed `<interruption_note>` in the user's own chat bubble — permanently. Both are fixed at the source rather than patched at the render. The artifact **"Shared with you" inbox now ships on by default** with a kill switch, so a fork gets the finished feature instead of having to discover a variable. Infrastructure adds `UserArtifactsIndex` to the existing `{prefix}-user-artifacts` table (one GSI operation) with a backfill for rows that predate it; nothing reads the index yet. **Requires a CDK deploy**, and two one-shot scripts are available post-deploy.

### 🚀 Added

- **Open the full announcement from the banner.** The banner text is now a control that opens the announcement's modal, so a notice too long for one line is readable without hunting for the What's New panel (#987)
- **`UserArtifactsIndex`** on the existing `{prefix}-user-artifacts` table (`GSI2PK=USER#{uid}`, `GSI2SK=ARTIFACT#{updated_at}#{aid}`), sparse over HEAD rows, plus `scripts/backfill_artifact_user_index_keys.py` to stamp rows written before 2026-09-04. The artifact writer stamps the keys on both write paths. The library listing still reads the base table in this release (#982)
- **`scripts/backfill_false_interrupted_markers.py`** — one-shot cleanup for the stale interrupted-turn markers left by the defect below. Dry-run by default; clears only `navigated_away` markers written more than 900s after the session's last message (#988)

### ⚠️ Changed

- **The artifact "Shared with you" inbox now defaults ON** with a kill switch (`ARTIFACT_SHARE_INBOX_ENABLED=false` to disable), reversing the opt-in default it shipped with in 1.18.0. The surface landed before the product decision did; that decision has now been made, and an opt-in default would silently cost every fork a finished feature (#986)

### 🐛 Fixed

- **Completed responses were being labelled "Response interrupted"**, with a Continue button that would resume an already-finished answer. The SPA released a session's `AbortController` only on the Stop button, never on normal stream teardown, so every finished turn still looked in-flight for the life of the tab and the next refresh or tab close attributed a `navigated_away` interruption to it — one departure marking every session streamed in that tab. The controller is now released on teardown, and `POST /sessions/{id}/interrupt` verifies a turn is genuinely in flight against the session's single-flight lease before recording a departure (#988)
- **An interrupted turn showed the model-directed `<interruption_note>` in the user's own chat bubble.** `displayText` — the clean copy of what the user typed — was written only by the stream coordinator's success path, so any turn that was stopped, dropped, or errored left the augmented prompt as the only text the UI could render. It is now written on `MessageAddedEvent`, when the user's message enters history and before the model call, so every exit path has it. Affected every prompt augmentation (RAG context, attachment guidance, MCP App context), not just interruption notes, and every model (#990)
- **The sidebar showed "No Chats Yet" while sessions were still loading.** The loading test read `value() === undefined`, but the resource short-circuits to `null` on the ordinary cold-start path — `SessionService` is constructed during `APP_INITIALIZER` before the BFF bootstrap resolves — and `reload()` preserves that `null` through the real fetch (#985)

### 🏗️ Infrastructure

- New `UserArtifactsIndex` GSI on `{prefix}-user-artifacts`. **One** index operation on an existing table, within the DynamoDB `UpdateTable` limit; `infrastructure/gsi-inventory.json` records it (#982)

## [1.18.0] - 2026-09-06

Artifacts stop being a per-conversation curiosity and become a place users go. There is a library at `/artifacts` with previews, rename, delete and an in-app viewer; artifacts can be **shared** with named people or the whole tenant; and sharing a conversation now shares the artifacts in it, which previously left the recipient staring at nothing where the owner saw cards. Alongside it, two more surfaces the platform had no way to do at all: **feature announcements** — an admin-authored What's New feed with a banner, a modal and per-announcement reach stats — and **mid-turn steering**, which lets a follow-up typed while the model is still working land inside the running turn at the next tool boundary instead of interrupting it. The SPA gains a **single-file rebranding surface** so a fork can change app name, greeting, logo and the entire color system without touching a component. On the cost side the GPT-5.6 family (Sol / Terra / Luna) is curated with verified rates, and every published GPT-5.6 rate in the catalog is corrected. **Requires a CDK deploy** (new `{prefix}-announcements` table, new IAM grants); no GSI operations on any existing table.

### 🚀 Added

- **Artifact sharing** — owners can share an artifact with specific email addresses or with any authenticated tenant user, and revoke at any time. Share records live on the existing `{prefix}-user-artifacts` table under a `SHARE#` prefix (two rows in one `TransactWriteItems`); no new table and no GSI. Recipients open a minimal-chrome `/shared-artifact/{shareId}` view that renders the pinned version and never touches an owner endpoint (#919, #920, #922, #927, #928)
- **"Shared with you" inbox** — `GET /shared-artifacts` lists artifacts shared with the caller, backed by fan-out pointer rows in the recipient's own partition (`PK=SHARED_WITH#{email}`). **Gated by `ARTIFACT_SHARE_INBOX_ENABLED`, default off.** The fan-out rows are written regardless of the flag, so turning it on shows a complete inbox with no backfill (#968)
- **All / Yours / Shared with you tabs** on the artifact library. The SPA discovers the inbox by calling it — a 404 means "no inbox in this environment" and it renders the tab-less library it always did, so no separate frontend flag exists (#970)
- **Artifact library page** at `/artifacts` — every artifact a user owns, list or grid, backed by `GET /artifacts/library`. No new index was needed: `user-artifacts` is already partitioned by user (#940, #950)
- **Grid-card previews** — library grid cards render a live, scaled-down iframe of the artifact through the deployed render path at a fixed 1024px virtual viewport. Previews mount lazily on intersection and are never re-minted, because each one costs a mint plus a render-Lambda invocation (#967)
- **Rename and delete** for artifacts, from the library, the docked panel and the inline card. `PATCH /artifacts/{id}` and `DELETE /artifacts/{id}` (#952, #957)
- **In-app artifact viewer** — artifacts open in a docked panel instead of depending on a pop-up window (#958)
- **Shared-conversation artifacts** — sharing a conversation now shares the artifacts in it. `create_share` pins the session's artifacts at their current versions into the S3 snapshot body, which makes the snapshot both the point-in-time record and the allowlist; no artifact share records are created (#971, #973)
- **Session-delete cascade** — deleting a conversation revokes the artifact shares created from it, on both the single and bulk delete routes (#931)
- **Feature announcements** — admin-authored release notices with a full lifecycle (draft → publish → revise → archive), targeting by role, and per-user acknowledgements. New `{prefix}-announcements` table (no GSIs), `GET /announcements` + ack endpoint for users, and `/admin/announcements` CRUD (#948, #966, #969, #972)
- **What's New surfaces** — a panel, a floating banner beside the chat composer, and a modal for high-priority announcements gated by the spec's §D8 rules (#976, #977, #979, #981)
- **Announcement reach stats** — `GET /admin/announcements/{id}/stats` and a reach column on the admin list, driven by ack funnel counters (#978)
- **Mid-turn steering** — a follow-up typed while a turn is still streaming is injected into that running turn at the next tool boundary, appended to the same user-role message that carries the tool results, so the agent reads it before choosing its next action. New `steering_applied` SSE event and `POST /sessions/{id}/steer`; transport is the session's existing single-flight lease row. Gated by `MID_TURN_STEERING_ENABLED` (default on) (#916, #921)
- **Single-file rebranding** — `frontend/ai.client/src/branding/brand.config.ts` is now the only file to edit to change app name, page title, greeting text, logo paths and the brand color system. Prestart/prebuild generators derive the full theme (brand tokens, an OKLCH-banded neutral surface ramp, and favicons) from it, with golden-file and parity specs pinning the output (#933)
- **GPT-5.6 Sol, Terra and Luna** curated in the model catalog on the `bedrock-runtime` OpenAI-compatible endpoint (#980)
- **`bedrock-runtime` OpenAI Responses transport** (`provider="bedrock-responses"`) with the `bedrock:CallWithBearerToken` grant it needs (#949, #959)
- **Multi-modal fine-tuning** — a task-type registry replaces the text-only assumption, adding image and image+text tasks in the API and the SPA, with a dollar-denominated quota (#944)
- Response-feedback spec (`docs/specs/`), a prompt-caching convergence watch, and the mid-turn steering spec (#942, #961, #921)

### ✨ Improved

- **Prompt-cache TTL is derived from the serving model** rather than assumed, so `cacheStatus` no longer misreads a hit as expired on models with a different TTL (#951)
- **Mantle models expose the caching controls** they were previously denied in the admin catalog (#963)
- **`supportsCaching` is forced on for providers that cache unconditionally**, so a model whose provider always caches is no longer reported as uncached (#960)
- **OpenAI-family token usage normalizes to disjoint buckets**, ending the double-count where cached tokens were included in the input total (#945)
- The library view toggle no longer stretches on narrow screens, and the grid card footer no longer overflows its card (#955)

### ⚠️ Changed

- **Explicit GPT-5.6 prompt-cache breakpoints ship OFF.** They were built, measured, and found **57% more expensive** than the provider's automatic caching, so the code stays and the default is off (#954, #956)
- An omitted `supported_param` is now treated as **unsupported**, not as pass-through — an empty `supportedParams` previously bypassed the parameter guard entirely (#915)

### 🐛 Fixed

- **Artifact share cascade used `BatchWriteItem`, which the app-api task role cannot call** — it failed closed in dev, leaving share links live after their conversation was deleted. `TransactWriteItems` authorizes against the underlying item actions; `BatchWriteItem` is its own IAM action. Replaced with per-row `DeleteItem` (#932)
- **An empty "Shared with you" tab said "No artifacts match your search"** with an empty search box, because the filtered-empty state gated on the library total rather than the tab's (#975)
- **"Pop-up blocked" was reported on every artifact open**, including successful ones (#953)
- A mid-turn steer rendered once per sync tick instead of once (#930), a follow-up typed while a turn was paused was dropped instead of queued (#934), and a steer bubble used a non-standard color (#935)
- A user bubble's overflow was measured once and latched; it is now re-measured (#937)
- A duplicate error toast fired alongside the shared-artifact page's own inline 404, and the artifact card's actions overlapped its title when the panel was docked — fixed with a container query, since the card is sized by the chat column and not the viewport (#927)
- The new-announcement form's submit button could never enable (#974)
- **GPT-5.6 rates were wrong three ways**: derived from a 1000x-wrong multi-model blend, then published in the model cards all along. Every rate in the catalog is corrected (#980, and the derivation method in the same PR)
- The cache-write premium and the Global/Regional rate tier were both wrong in cost derivation (#914)
- Knowledge-base retrievability is confirmed with a filtered query and `TEXT_INDEXED` is classified correctly (#908)
- Generative VLMs are excluded from the dual-encoder fine-tuning task, and instance types are validated (#944)

### 🔒 Security

- **All 47 open Dependabot alerts cleared** across backend, frontend, infrastructure, docs-site and the backup/restore scripts (#924)
- **The custom HuggingFace model id is validated against an anchored repo-id pattern** before it is interpolated into a Hub request path or forwarded to the training container as `model_name_or_path`. The call site's comment had claimed this validation since before the release; only non-empty and length were actually checked. The host was always hard-coded, so this was never an arbitrary-host SSRF — but a value carrying dot-segments, extra slashes, a query or a fragment could change the meaning of both sinks
- **CodeQL alerts remediated: 11 high, 20 medium, 9 note** — log injection, unused imports and related findings across 18 backend modules and one SPA page. The nightly workflow is extended in the same pass (#925)

### 🏗️ Infrastructure

- **New `{prefix}-announcements` table** — one table, two item shapes (announcement rows under a fixed `ANNOUNCEMENTS` partition, per-user ack rows under `USER#<id>`). **No GSIs.** Table name published to SSM at `/{prefix}/admin/announcements-table-name` (#966)
- **`CDK_ARTIFACT_SHARE_INBOX_ENABLED`** — new deploy variable, default off, threaded to the app-api container as `ARTIFACT_SHARE_INBOX_ENABLED`. Gates the inbox read only (#968)
- **`bedrock:CallWithBearerToken`** granted to the inference-api role. The `bedrock-runtime` OpenAI-compatible endpoint authenticates under the `bedrock` service namespace, not `bedrock-mantle` — granting only the Mantle action returns a 401 (#959)
- `infrastructure/gsi-inventory.json` gains `announcements` with an empty index list. **No index operations on any existing table.**

### 📦 Dependencies

- Backend: `cryptography` 48.0.1 → 50.0.1, `aiohttp` 3.14.1 → 3.14.3, `pandas` 2.3.3 added (fine-tuning dataset contract)
- Frontend: Angular 21.2.17 → 21.2.19, `mermaid` 11.15.0 → 11.16.1, `postcss` 8.5.12 → 8.5.28, `sharp` 0.33.0 and `tsx` 4.23.12 added (branding generators), `dompurify` ≥3.4.13, `undici` ≥7.29.0, `hono` ≥4.12.34
- Infrastructure: `aws-cdk-lib` 2.262.0 → 2.265.0, `brace-expansion` ≥5.0.9

### 🔧 CI/CD

- The SPA `prestart` and `prebuild` scripts now run the four branding generators (brand theme, surface theme, surface colors, favicons) before the app builds (#933)
- Nightly workflow extended alongside the CodeQL remediation (#925)

### 📚 Docs

- GPT-5.6 live verification, model-family findings, the prod gpt-5.4 cache-rate closure, and the corrected `global.*` SCP finding (dev only — prod is unaffected) (#962, #964, #965)
- Kaizen research and review-prep for 2026-09-04, and a prompt-caching convergence watch (#929, #961)

## [1.17.0] - 2026-09-02

Reliability, security and observability. Every CloudWatch alarm in the stack now notifies somebody — before this the stack had 13 alarms and **none of them were routed**, two of which watched metric names that exist in no namespace and had read as healthy since the day they were created. A production outage post-mortem (session `5f34d2b0`) drives four chat-path changes: Bedrock's transient faults are retried, a retry and a long silence are both visible to the user, and attachments a failed turn never delivered are re-sent. Four security findings are closed, including a High-severity OIDC login CSRF in the BFF auth flow and a privilege-escalating stored XSS in skill resources. The Bedrock Managed Knowledge Base migration — still off by default — gets eleven defects fixed from its first real runs in dev. **Requires a CDK deploy**, and one manual step after it: subscribe your team to the new alarm topic (see [step-05-verify](.github/docs/deploy/step-05-verify.md#6-subscribe-to-platform-alarms-required--not-automated)).

### 🚀 Added

- **Single SNS alarm topic** (`{prefix}-alarms`) that every alarm routes to, encrypted with a customer-managed KMS key. The CMK is required, not a preference: CloudWatch cannot publish to a topic encrypted with the AWS-managed `alias/aws/sns` key, and that failure is silent — the alarm fires, the console shows it, the notification is dropped. Topic ARN published to SSM at `/{prefix}/observability/alarm-topic-arn` and as a CfnOutput (#910)
- **`AlarmFactory`** — the only sanctioned way to create an alarm. Attaches `AlarmActions` *and* `OKActions` as a consequence of being used, so an unrouted alarm now requires deliberately bypassing it. A source-level test fails the build if any file under `lib/` calls `new cloudwatch.Alarm()` directly (#910)
- **ALB alarms** (6): ELB 5xx, target 5xx, unhealthy hosts, target connection errors, rejected connections, and a streaming-aware p99 latency floor (#910)
- **ECS service alarms** (3): CPU, memory, and running-task-count below desired (#910)
- **DynamoDB alarms** (27): a combined read+write throttle alarm per table naming that table, plus one account-level `UserErrors` alarm (#910)
- **Lambda alarms** (21): errors and throttles across every runtime function, including `artifact-render`, `rag-ingestion` and the four kb-migration functions which previously had none, plus dead-letter-queue depth on the kb-ingestion DLQ (#910)
- **AI-path alarms** (9): Bedrock invocation throttles, server errors and `EstimatedTPMQuotaUsage` (the only *leading* indicator in the set — visible before throttling starts), AgentCore Memory hot-path errors and throttles, Gateway MCP errors and throttles, Code Interpreter session errors and concurrent-session count (#910)
- **`{prefix}-platform-health` dashboard** — one pane answering "is the platform healthy right now": traffic and errors, then saturation, then every alarm's current state. Links to the two existing dashboards rather than restating them, which keeps the stack at exactly 3 (CloudWatch's free ceiling) (#910)
- **`observability` configuration section** — 18 single-scalar tunables with `CDK_OBSERVABILITY_*` overrides, cost-conscious defaults, and validation that rejects retention values CloudWatch does not accept and X-Ray sampling rates given as percentages (#910)
- **`model_retry` SSE event** — the backend now tells the SPA when it is retrying a failed model call instead of surfacing it. The loading indicator swaps its cycling phrases for a fixed amber notice, cleared on `message_start`/`done` (#905)
- **Stall indicator** — the loading indicator says "Still working…" after 30s of silence and "Still working — this is taking longer than usual." after 90s, driven by a client-side liveness stamp on every stream event. A known retry outranks the stall notice (#907)
- **Attachment recovery** — a turn that dies before the model reads its inline documents now re-sends them on the next turn, via a write-ahead marker on the session row that survives every way a turn can die, including a dropped stream. Bounded to the single following turn, discarded after an hour, and the user's own attachments always win (#905)
- **`BedrockTransientRetryStrategy`** — `ServiceUnavailableException`, `InternalServerException`, `ModelNotReadyException` and `ModelTimeoutException` are now retried under the existing four-attempt backoff. Only when they fire *before* the response stream opens, so a retry can never replay visible output. `RETRY_TRANSIENT_SERVICE_ERRORS=false` restores stock behavior without a deploy (#905)
- `.kiro/steering/observability.md` — the gotchas that silently break alarms, plus a first-response runbook for every alarm (#910)
- `scripts/local-dev/run-kb-migration.py`, `kb-doc-timings.py` and `kb-compare-engines.py` — in-process drivers and read-only diagnostics for the managed-KB state machine (#898, #899)

### ✨ Improved

- A Bedrock 503 no longer reads as "I ran into a problem with the AI model". Two classifiers both keyed on `"throttl"` and neither recognized service-unavailable; a shared `is_service_unavailable_error` predicate now says the fault is on the provider's side and that we already retried (#905)

### ⚠️ Changed

- **Log retention is one configured value** (`observability.logRetentionDays`, default 30) applied to all 15 log groups through `logRetentionFor(config)`. Previously every construct hardcoded `ONE_WEEK`, except AgentCore Memory which used `ONE_MONTH` — differing silently rather than deliberately. A source guard fails the build on any hardcoded `RetentionDays` (#910)
- **No `config.production` branching in observability code.** This repo is forked by many institutions: a fork with one environment should not have to reason about a `production` boolean, and a fork with three should not be limited to two. Per-environment differences now live in the forker's deployment config as single values. Enforced by test (#910)
- **Skill resource files are served as `attachment`, never `inline`**, with their media type re-derived from the filename at serve time rather than reflected from the stored row — which is what neutralizes rows written before the upload allowlist existed, so no data migration is needed. Both SPA callers fetch these over XHR for an in-app viewer; nothing navigates to the URL (#904)
- **Managed KB no longer pins the embedding model.** `embeddingModelType: CUSTOM` and `rerankingModelType: MANAGED` are mutually exclusive — AWS rejects the combination — and measurement settled it: the pin scored 1.00/0.982/0.952 (flat, unusable for a small context cap) against managed reranking's 0.413/0.199. On managed retrieval Bedrock embeds both sides, so query/index consistency is its invariant, not ours. `embeddingModelId`/`embeddingDimensions` are no longer recorded, since nothing here knows what Bedrock chose (#898)

### 🐛 Fixed

- **A completed answer could tell the model it was cut short.** The client's Stop writes `lastTurnInterrupted` immediately, but the server only observes the armed cancel on a lease heartbeat that sleeps 10s *before* its first check — so a turn finishing inside that window completed normally and left the marker behind. The next turn then prepended a note saying the user stopped the previous response and not to resume it, every clause of which was false, and it demonstrably steered the answer. A turn that reaches the end of the success path now clears the marker, whatever the client signalled (#909)
- **A session id could be forked across two users.** `_get_session_by_gsi` returned `None` both for "no such session" and for "exists, but owned by someone else", so opening someone else's `/s/{sessionId}` link created a *second* metadata row under the requester — the `attribute_not_exists(PK)` guard cannot catch it, because the new row has a different PK. Not a confidentiality bug (conversation content lives in AgentCore Memory keyed by actor id, so the second user saw an empty thread), but it duplicated the row, mis-attached spend, and made the original owner's session resolve non-deterministically afterwards. Both GSI lookups now scan for the caller's own row rather than reading `items[0]`, since forked rows already exist (#906)
- **Bedrock's transient service faults were never retried.** Strands' stock retry strategy covers `ModelThrottledException` only, and `BedrockModel` maps exactly one error code to it — every other fault re-raised as a raw botocore `ClientError`, so the configured four-attempt backoff never ran. A prod `ConverseStream` carrying two PDFs failed with `ServiceUnavailableException` after 95.6s, billed 56,440 uncached input tokens, and returned nothing (#905)
- **The two AgentCore Runtime alarms were watching metrics that do not exist.** They used namespace `bedrock-agentcore` with `InvocationCount` / `InvocationErrors` / `InvocationLatency`. Verified against the live account: that namespace is real but holds only the OpenTelemetry/Strands *application* metrics, and those three names exist in no namespace at all. Corrected to `AWS/Bedrock-AgentCore` with the verified `Resource` + `Operation` + `Name` dimension set, and split into four alarms — `SystemErrors` (AWS's fault) separated from `UserErrors` (ours), plus a new throttle alarm (#910)
- **The AgentCore latency alarm would have fired on healthy traffic.** Its 30-second threshold sat *below* the observed maximum: measured over 14 days, average turns run 3.0–4.5s with daily maxima reaching 24.4s, because the chat path is SSE and the runtime does not finish a request until the stream closes. Floors now default to 120s (#910)
- **The `agentcore-observability` dashboard's token-usage widget was always empty** — `InputTokens`/`OutputTokens` do not exist, and the token metrics that do exist in that namespace are Memory-strategy counters dimensioned by `StrategyId`, not model tokens. Removed; the header now points at the prompt-cache dashboard for real token accounting (#910)
- **X-Ray recorded a trace for every single agent invocation** in any deployment that never set `production` — `fixedRate` was `1.0` with a 50/sec reservoir on that branch, at $5 per million traces recorded. Now a single configured value defaulting to 1% with a 1/sec reservoir (#910)
- **The AgentCore Runtime's log group had no retention policy and grew forever.** It is created by the AgentCore service rather than CloudFormation, so a CDK `LogGroup` cannot set it. An `AwsCustomResource` calls `logs:PutRetentionPolicy` instead — idempotent, and it creates the group if the runtime has not yet been invoked (#910)
- **Managed KB: the legacy pipeline never stood down for a promoted knowledge base.** Routing exclusivity was enforced on one side only, so every document added to a promoted KB was indexed twice — and worse, two writers owned one `status` field and the last one won by luck. Observed both ways in dev: a PDF marked `complete` 65s before the managed KB could answer for it, and an image-only PDF marked `failed` by Docling while Bedrock's image extraction had indexed and served it correctly. `handler.py` now resolves the engine before writing any status and returns early for `managed` (#900)
- **Managed KB: deleting a document never removed it from the managed knowledge base.** `cleanup_service` removed the legacy S3 Vectors copy and the `DOC#` row and left the managed copy indexed forever — paid for at $5.00/GB-month against S3 Vectors' ~$0.15, silently consuming `top_k` slots that the status filter then dropped, with the one fail-open branch of that filter left load-bearing. A third engine-gated phase is conjoined into `all_succeeded`, and unlike the ingestion gate an unreadable record **fails** rather than assuming legacy, because reporting success on a failed managed delete would remove the row *and* leave the content (#900)
- **Managed KB: provisioning could strand a knowledge base unrecoverably.** `CreateKnowledgeBase` returns while still `CREATING` (measured 47–124s to `ACTIVE`), and `CreateDataSource` was called immediately; `awsKbId` was only written after *both* creates succeeded, so a failure between them left a record with no identifier and every later attempt was refused permanently on the unique name. Now: an explicit bounded wait for `ACTIVE`, `awsKbId` persisted the moment the create returns (guarded on `attribute_not_exists`), and adopt-by-name recovery on a name-collision `ConflictException` — skipping terminal statuses, so adoption cannot take a knowledge base that is being deleted (#889, #898)
- **Managed KB: ingestion gave up before indexing finished, and re-ingested while it ran.** The consumer polled a *retrieval* for 30s — smaller than the documented lower bound for PDF ingestion — and, because `IngestKnowledgeBaseDocuments` is fire-and-forget, every EventBridge redelivery re-submitted the document and restarted the work it was waiting for. A 1.5MB PDF sat at `uploading` indefinitely with a fully retrievable copy in the KB. `handle_object` now probes `GetKnowledgeBaseDocuments` first and branches on the real `DocumentStatus` enum, with a 600s budget that a cross-language test asserts fits inside the Lambda timeout (#901)
- **Managed KB: `indexedAt` was fabricated** — set from the local clock the moment the ingest call returned, presented as when indexing finished, minutes apart for a large document. Now Bedrock's own `updatedAt` (#901)
- **Managed KB: `verify` failed good migrations for being asked too early.** The canary queried a freshly-ingested document before it was retrievable (measured ~45s on a fresh KB, against a warm 0.75–1.03s figure) and treated the empty result as terminal. Now defers via `records.defer_verify`, bounded by `MAX_VERIFY_ATTEMPTS` (#898)
- **Admin "Discover from server" returned 403 for every IAM-authenticated MCP server.** `POST /admin/tools/discover` signs with the app-api task role, which held `AddPermission`/`RemovePermission`/`GetFunctionUrlConfig` but never `lambda:InvokeFunctionUrl` — so admins had to type each tool name by hand in every environment (#911)

### 🔒 Security

- **OIDC login CSRF / session fixation in the BFF auth flow (High).** `GET /auth/login` minted a `state`, stored it server-side, and issued no browser-side material at all — no state cookie, no PKCE, no nonce — and `GET /auth/callback` treated "this state exists in the store" as proof the request continued a login *this* browser started. An attacker could mint a state anonymously, authenticate at the IdP themselves, and lure a victim to `/auth/callback?code=<theirs>&state=<captured>`, silently issuing the victim a live session for the attacker's account (reported against a `system_admin` identity). Login now returns a 32-byte secret in a `__Host-bff_oauth_state` cookie and commits only its SHA-256 digest, checked with `secrets.compare_digest` **before** the state-store lookup so a probe cannot burn an in-flight state. PKCE (S256) and OIDC nonce verification are added end-to-end as defense in depth. A state row carrying no digest fails closed (#903)
- **Privilege-escalating stored XSS in skill resources.** A zero-privilege user could upload bytes labelled `text/html` — the routes persisted the client-supplied multipart Content-Type verbatim and permitted an `.html` filename — and the read routes reflected that type with `Content-Disposition: inline` while the CloudFront `/api/*` behavior carried no response-headers policy. Because app-api shares an origin with the SPA, the file parsed as a top-level HTML document and its inline `<script>` ran in a `system_admin`'s session. Closed at three independent layers: an extension-derived upload allowlist (`apis/shared/skills/resource_types.py`) that ignores the client Content-Type entirely, serve-time re-derivation plus `attachment` + `nosniff` + `default-src 'none'; frame-ancestors 'none'; sandbox`, and a new `ResponseHeadersPolicy` on the CloudFront `/api/*` behavior as an edge backstop (#904)
- **Cross-owner write on the admin per-object skill routes.** `GET /admin/skills/` narrows to `owner_id == "system"`, but every per-object route read the row by id with no predicate — so an actor holding only `admin.skills` could read and rewrite a private, user-owned skill's instructions (instruction-trusted content that steers its owner's agent) while the owner was 403 on the same route. `require_catalog_skill()` applies the predicate in the service and at the route layer; non-catalog rows now 404 with the same message template as a nonexistent id, so the surface no longer works as an existence oracle (#902)
- **AST allowlist bypass in the code-execution sandbox.** `visit_Attribute` checked only for dunders, so an allowlisted module that itself imports a host module re-exported it — `pd.io.common.os.popen(...)` reached the full `os` module with no import statement in the submitted source. Attribute nodes are now checked against the same denylist as bare names, `ImportFrom` members are checked too, ten missing host modules are covered, and the adjacent deserialization sinks (`read_pickle`/`to_pickle`/`read_hdf`/`to_hdf`/`load`) are refused. The disclosed payload was run through both policy versions: pre-fix accepted, post-fix rejected (#902)

### 🏗️ Infrastructure

- New `grantManagedKbDocumentDeletion` for the app-api task role and the kb-sync worker — deliberately *not* `grantDirectIngestion`, so a bug in the delete path cannot add content and a bug in the ingest path cannot remove it (#900)
- `bedrock:StartIngestionJob` added to the managed-KB worker and ingestion-consumer roles. AWS authorizes `IngestKnowledgeBaseDocuments` under that adjacent action name, so the grant naming only the API the code calls reviewed as complete, deployed clean, and failed on the first real upload — the third time this shape has shipped on this feature (#898, #900)
- `lambda:InvokeFunctionUrl` added to the app-api task role, and both it and the runtime role's `ExternalMCPLambdaAccess` widened to cover the `mcp-<server>-<env>` naming convention alongside `<prefix>-mcp-*` (#911)
- `apis/shared/kb_backend/` added to `Dockerfile.rag-ingestion` and `Dockerfile.kb-sync`, and to `build-one.sh`'s `SOURCE_DIRS` for both, so the content hash moves with the engine gate (#900)
- Stack resource count rises to 382 of CloudFormation's 500 limit (from 308); a guard test fails above 460 (#910)
- Alarm-topic subscriptions are deliberately **not** infrastructure-as-code — a test asserts zero subscription resources exist, so the decision cannot be quietly reversed (#910)

### 📚 Docs

- Deploy guide gains a required post-deploy step for subscribing to the alarm topic, with protocol options and verification (#910)
- `.kiro/specs/managed-kb-migration/HANDOFF.md` rewritten and extended with defects 25–36, a retraction of a false alarm that had been listed as the top open risk, and the structural note that an SSO-driven local driver is broader than every Lambda role and so cannot find IAM defects at all (#899)

## [1.16.0] - 2026-08-28

Minor release on knowledge bases, the marketplace review flow, and fine-tuning. The Bedrock Managed Knowledge Base migration lands **inert** — every managed-KB flag is default OFF, and the owner-facing upgrade card only appears where `CDK_MANAGED_KB_MIGRATION_ENABLED=true`. Marketplace admins can finally read, test-drive and decline a submission instead of approving on a name and a category alone. Fine-tuning was unreachable in every deployed environment and now isn't — it becomes **reachable by default** on this deploy, with `CDK_FINE_TUNING_ENABLED=false` as the kill switch. Two live RAG behaviours change regardless of flags: queries clamp at 10,000 characters on both backends, and the document-status filter now fails **closed**. **Requires a CDK deploy** — `platform.yml` (set `CDK_TAG_ENVIRONMENT` first), then `backend.yml` (two new kb-migration jobs), then `frontend-deploy.yml`.

### 🚀 Added

- **Bedrock Managed Knowledge Base migration**, shipped dormant behind nine `CDK_MANAGED_KB_*` flags. Adds a shared Bedrock KB service role, four `DockerImageFunction`s on one image (worker, dispatcher, reconciler, ingestion consumer) with a DLQ, three EventBridge rules, four CloudWatch alarms, and a sparse `KbWorkIndex` GSI (#884)
- Owner-facing knowledge-base upgrade card and `/assistants/{id}/knowledge-base/upgrade` router (`GET` status, `POST` enroll, `/retry`, `/notice`) with derived phases `none|available|in_progress|succeeded|failed`; also surfaces stranded documents the ordinary list hides (#884)
- Marketplace submission review — `GET /admin/agents/{agent_id}/submission` returns the frozen `submittedVersion` snapshot (instructions, bound capabilities, model, starters, publisher, reachability) behind a new SPA route `/admin/marketplace/review/:agentId` (#882)
- Reviewer **test drive** — a `review_preview` invocation resolves the reviewed snapshot and bypasses the PRIVATE check after re-resolving `admin.marketplace` against the caller's own roles (new `has_admin_scope` predicate); runs on a `preview-` session and skips bookkeeping writes (#882)
- New terminal listing state **`rejected`** — admin-only from `in_review`, requires a reason, allows revise-and-resubmit; `rejected → private` keeps delete reachable. No edge to `published` (#882)
- `@`-mentions are set apart in the user's own message, matched against the known agent-name list rather than `@\w+` so names with spaces work and `@here`/npm scopes/emails aren't bolded (`mention-text.component.ts`)
- `scripts/teardown/managed-kb.sh` — tag-scoped teardown for managed KBs, which are created at runtime and are not CloudFormation children; `destroy.sh` runs it as Phase 0 and aborts the teardown on failure (#884)
- `scripts/local-dev/refresh-env.py` — rebuilds `backend/src/.env` from the deployed app-api task definition, preserving a `KEEP_LOCAL` set; dry-run by default (#884)

### ✨ Improved

- Submitting an agent no longer requires ticking a mandatory "make public" checkbox — an amber disclosure states that submitting makes the agent public, and `makePublic` is always sent. Backend `_visibility_block` is unchanged, so a direct API caller that omits it is still refused
- The review test-drive panel is viewport-sized and sticky while the reviewer scrolls the instructions, with an expand control that spans both columns by class change only, so the reviewer's conversation survives the toggle. Empty summary/system prompt render explicit "none" text (#883)

### 🐛 Fixed

- **Fine-tuning was unreachable in every deployed environment** — `/api/fine-tuning/access` returned 404 because `FINE_TUNING_ENABLED` was never set on the app-api container, and `CDK_FINE_TUNING_ENABLED` had had no reader since the single-stack migration (#396). `config.ts`, `app-api-service-construct.ts` and `platform.yml` now wire it, plus `CDK_FINE_TUNING_DEFAULT_QUOTA_HOURS` and the never-forwarded `CDK_FINE_TUNING_CORS_ORIGINS`
- **A JSONL dataset — the format the upload page names first — died ~5 billed GPU-minutes into training** with `No CSV file found`. `sagemaker_scripts/train.py` reads JSONL and JSON alongside CSV via a dispatch table and validates the promised `text`/`label` columns; unreadable formats are rejected at `/presign` and again at `POST /jobs`, the last gate before SageMaker provisions a GPU (#893)
- **The admin fine-tuning cost dashboard reported $0.00 and 0 jobs for every period** while jobs were billing. Three stacked faults: the `StatusIndex` PK was queried with SageMaker's `"Completed"`/`"Stopped"` casing against records stored `"COMPLETED"`/`"STOPPED"`; `FAILED` was excluded although AWS bills partial runs; and training/inference share the table and index, so training is now filtered on the `JOB#` sort-key prefix
- **An unpriced `instance_type` ran real GPUs and recorded $0.00** — it arrived unvalidated off the request body on both create paths, and `calculate_cost` falls back to `0.0` outside its 11-entry map. The quota meters GPU-hours, not dollars, so a 10-hour allowance buys ~$14 on `ml.g5.xlarge` or several hundred on a larger unlisted type. Both paths validate the resolved type and 400 with the supported list (#894)
- **Arrow keys could not walk the `@`-mention menu** — `keyup` re-ran `syncMentionToken`, resetting the highlight to row one on every press. The highlight now resets only when the token itself changed, and the active row scrolls into view (#895)
- **JWT role mappings rejected IdP group names containing spaces**, 400-ing the whole `PATCH /api/admin/roles/{role}` payload including untouched entries. The pattern now allows single internal spaces; the error names the offending entry with invisible characters escaped as `<U+XXXX>`, and `_FORBIDDEN_PROTECTED_MAPPINGS` compares case-folded with space/hyphen/underscore as one separator so `All Users` stays blocked now that it's typeable (#880)
- Image attachments showed the browser's broken-image glyph in long turns — presigned GET URLs live 10 minutes and `loading="lazy"` tiles often fetch after expiry. All three render sites now re-mint once on `(error)`; the lightbox pre-refreshes within 30s of expiry (#879)
- The managed-KB dispatcher raised `KB_MIGRATION_WORKER_FUNCTION_NAME is not set` on every tick — the construct published `MANAGED_KB_WORKER_FUNCTION_NAME`. A second mismatch silently replaced the operator's configured retention window with the 30-day code floor. A new contract test parses every `os.environ` read in the handlers and asserts the construct sets each and publishes nothing unread (#887)
- The first real migration failed with `AccessDeniedException` on `bedrock:TagResource` — AWS authorizes tagging separately from `CreateKnowledgeBase`. Adds `bedrock:TagResource` and `bedrock:ListTagsForResource`; without the second, the daily orphan sweep would have reported a clean account forever (#888)
- A dev deploy tagged its managed KBs `ManagedKbEnvironment=prod` — `config.production` is `true` everywhere and `config.tags` had no `Environment` key — so the tag-scoped teardown would have matched nothing and reported success, leaving billed KBs alive. New `CDK_TAG_ENVIRONMENT` variable, forwarded as flat-dotted `--context tags.Environment=` (#885)
- A refused marketplace decision showed the backend message twice, inline and as a global toast. `SUPPRESS_ERROR_TOAST` is set on exactly the four calls that render inline; takedown on the Listings page has no inline region and keeps its toast, pinned by a test (#890)
- The inline decision error rendered 565px above the sticky decision bar — off-screen at the moment of the click. Load failures stay at the top; a new `decisionError()` renders inside the sticky bar directly above Approve / Request changes / Decline

### ⚠️ Changed

- **The RAG document-status filter now fails CLOSED.** Both table-level fallbacks in `_filter_vectors_by_document_status` (unset `DYNAMODB_ASSISTANTS_TABLE_NAME`, and the outer `except`) drop every chunk instead of returning them unfiltered, log at ERROR and emit `KbStatusFilterFailClosed`. Any retrieval-serving service missing that variable now returns zero chunks (#884)
- **Retrieval queries clamp at 10,000 characters on both backends**, including the legacy S3 Vectors path that previously accepted ~32,000. Applied in the facade before dispatch, emits `KbQueryClamped`, never raises (#884)
- Retrieval runs under an explicit `kb_access.granted(...)` grant threaded from both call sites instead of the facade re-resolving. On the marketplace `review_preview` path the permission is deliberately `None`, so **a reviewer test-drives a RAG-backed agent with an empty knowledge base** — fail-closed by design (#882, #884)
- `rag_service.py` is now a facade over a `KnowledgeBaseBackend` protocol with score direction normalized to `relevance` (higher-is-better) inside the S3 Vectors adapter; the `distance` key is still emitted for the existing HTTP consumer. Public signature and both call sites unchanged (#884)
- `.txt` dropped from the fine-tuning **training** upload copy — it cannot express a label. It remains valid for inference input (#893)

### 🏗️ Infrastructure

- New GSI **`KbWorkIndex`** (`GSI7_PK`/`GSI7_SK`, projection ALL) on the existing rag-assistants table — sparse, written exclusively by `kb_backend/records.py`, registered in `gsi-inventory.json`. This is the release's one GSI operation; anything else adding an index to that table must ship separately (#884)
- `ManagedKbRoleConstruct` — one Bedrock KB service role with `aws:SourceAccount` + `ArnLike AWS:SourceArn` confused-deputy conditions, S3 read conditioned on `aws:ResourceAccount`, `bedrock:InvokeModel` pinned to `amazon.titan-embed-text-v2:0`, and `iam:PassRole` conditioned on `iam:PassedToService` (#884)
- `KbMigrationConstruct` — four Lambdas + DLQ + log groups; dispatcher rule `rate(15 min)` created **disabled** unless `migrationEnabled`, reconciler rule `rate(1 day)` **always enabled** in report-only mode, documents rule enabled when either flag is on; four alarms in namespace `${projectPrefix}/ManagedKb`, all NOT_BREACHING on missing data; SSM parameters publishing the four function names (#884)
- `documentsBucket.enableEventBridgeNotification()` — additive, because S3 rejects two overlapping-prefix notification configs and the existing rag-ingestion notification is untouched (#884)
- Nine new `CDK_MANAGED_KB_*` variables. The three booleans deliberately invert the repo's default-ON idiom — managed storage is $5.00/GB-month against ~$0.15 — using `parseBooleanEnv`, which maps unset *and* empty to `undefined` so an unset Actions variable cannot arm them (#884)
- `scripts/common/load-env.sh` forwards each `CDK_MANAGED_KB_*` only when non-empty, as **flat dotted** `--context managedKb.<key>=` (`--context a.b=c` sets `context["a.b"]`; it does not build a nested object), and fails at deploy time naming any boolean that isn't `true|false|1|0|empty` (#884, #885)
- New app-api env vars: `MANAGED_KB_MIGRATION_ENABLED`, the byte caps, `MANAGED_KB_METRIC_NAMESPACE`, `FINE_TUNING_ENABLED`, `FINE_TUNING_DEFAULT_QUOTA_HOURS`

### 🔧 CI/CD

- `backend.yml` gains `build-kb-migration` (ubuntu-24.04-arm) and `deploy-kb-migration-code`, which points all four functions at the one image tag. Until they run, the Lambdas stay bootstrap no-ops (#886)
- `Dockerfile.kb-migration` pins `boto3==1.43.68` **functionally, not for hygiene** — the base image's 1.40.4 has no `managedKnowledgeBaseConfiguration` shape and every `CreateKnowledgeBase` fails with `ParamValidationError`. Three tests guard the pin (#886)

### 📚 Docs

- Weekly kaizen research scan and review prep for 2026-08-28; review queue trimmed 39 → 38 open, retiring the tool-mutation-probe entry and striking two MCP Apps prerequisites and a stale Strands #3758 caveat (#891, #892)
- `.github/docs/deploy/step-03-github-config.md` documents the managed-KB flags and their deliberate default-OFF posture (#884)

## [1.15.0] - 2026-08-17

Minor release on attachments and external tools. PowerPoint decks can now be uploaded and handed to the PowerPoint toolset, and attachment cards survive a reload — a gap that also affected spreadsheets. OAuth-gated MCP servers no longer lose their tools permanently when the pre-flight runs on a cold token cache, and an abandoned consent prompt no longer bricks every later message in the conversation. Two IAM grants missing in production are fixed, and ALB access logs are enabled so a mid-stream disconnect can be attributed to whoever actually ended the connection. **Requires a CDK deploy** — run `platform.yml`, then `backend.yml`, then `frontend-deploy.yml`.

### 🚀 Added

- `.pptx` uploads accepted in the SPA and routed to the PowerPoint toolset, with a presentation carve-out that keeps decks out of the inline document set Bedrock cannot encode (#868)
- Slide-deck preview card for `.pptx` attachments — presentation icon and a stacked-slides mock in place of the generic grey file chip (#873)
- `navigated_away` interruption reason, attested by a SPA `pagehide` handler so refreshes, tab closes, and navigations leave the unattributable `connection_lost` bucket (#864)
- ALB access logs to a 30-day SSE-S3 bucket, recording `elb_status_code`, termination reason, and `request_processing_time` for connection-termination attribution (#867)

### 🐛 Fixed

- OAuth-gated MCP tools were dropped permanently when the registration pre-flight 401'd against a cold `oauth_token_cache`; the runtime now consults the AgentCore vault, warms the cache and retries, or records a consent gap instead of dropping the tool silently. 20 turns hit this in prod in 24h (#872)
- An unreachable MCP server was misread as an OAuth consent gap, showing a Connect prompt that completing consent could never satisfy; only 401/403 now counts, with the status read through the wrapped `ToolProviderException` → `MCPClientInitializationError` → `ExceptionGroup` chain (#876)
- An abandoned OAuth-consent or tool-approval pause left `InterruptState.activated` set on the cached agent, so every later turn in the session failed with a non-recoverable `stream_error`; a fresh turn now abandons the stale pause and drops history back to the last completed assistant turn (#874)
- `.pptx` and spreadsheet attachment cards vanished on reload — carved-out files never reached the `[Attached files: …]` marker the SPA rebuilds them from, and a lone deck left no trace at all (#873)
- app-api was missing `s3vectors:DeleteVectors`, so document cleanup exhausted its retries on every vector delete and orphaned chunks in the index until TTL — two bulk cleanups failed outright in one hour (#870)
- The AgentCore runtime role lacked read access to the user-settings table, so `get_settings` swallowed the `AccessDenied` into `DEFAULT_SETTINGS` and silently ignored each user's saved `defaultModelId` (#870)
- `validateFile` accepted a file by extension when the browser reported no MIME, but `uploadFile` then sent `application/octet-stream`, 400-ing an upload the UI had just accepted; `resolveMimeType()` now resolves from the extension (#868)

### ⚠️ Changed

- SSE contract: `oauth_required.interruptId` is now optional. The pre-flight flavor has no paused turn to resume — clients must show the Connect affordance without attempting a resume (#872)
- `build_prompt` takes a new `attachment_names` argument, defaulting to the names in `files` so existing callers are unchanged (#873)

### 🏗️ Infrastructure

- New ALB access-log S3 bucket (SSE-S3, 30-day expiry). SSE-KMS is not an option — the ELB log-delivery service fails silently against a KMS-encrypted bucket (#867)
- New app-api env var `FILE_UPLOAD_MAX_SIZE_BYTES_PRESENTATION` (25MB), a deck-specific ceiling above the general 4MB inline-document cap (#868)
- Synthing the ALB construct now requires a concrete region, since CDK resolves the regional ELB log-delivery principal for the bucket policy (#867)
- `S3VectorsQueryAccess` gains `s3vectors:DeleteVectors`; new `UserSettingsTableReadAccess` on the AgentCore runtime role (#870)

### 📚 Docs

- AgentCore Evaluations spike findings and eval-harness scope (#862)
- Expanded Bedrock Managed KB evaluation with recommendations (#867)
- G3 document-citations probe findings — the premise was wrong; visual PDF understanding is unconditional and citations are text-layer-only (#869)
- Weekly kaizen research scan and review prep for 2026-08-14, plus nine stale review-queue entries resolved (#871, #875)

## [1.14.1] - 2026-08-13

Patch release on the streaming interrupt path. A dropped SSE connection no longer bricks the next message in the conversation — the fix users are most likely to notice, since the failure presented as a "Network error" followed by a fatal "Chat Request Failed" on the resend. Stop now reaches an in-flight MCP call instead of waiting it out, and a cancelled turn no longer sticks to the cached agent and refuses every subsequent message. Session persistence moves off the asyncio event loop, and the Strands/AgentCore libraries move to the versions those fixes require. **No CDK deploy** — `backend.yml`, then `frontend-deploy.yml`.

### 🐛 Fixed

- **A dropped SSE stream leaked its single-flight session lease, bricking the next message.** The release sat behind an `await` in the stream generator's `finally`, and Starlette cancels a disconnected `StreamingResponse` with an anyio cancel scope — which is level-triggered, so every checkpoint inside it raises, cleanup included. The case that ran the `finally` was the case that guaranteed it never finished. The lease then survived its full 90s window and rejected the user's resend as a duplicate turn. Shielded, using the same idiom `_persist_interruption` already used (#863)
- **SSE connections are kept warm with keepalive comment frames.** CloudFront's `OriginReadTimeout` and the ALB's `idle_timeout` are both 60s, with no keepalive anywhere in the chat path, so a turn that legitimately went quiet longer than that — a slow tool, a burst of MCP calls — was cut by the platform. Of 47 dropped turns measured over 5 days, 11 died in a 62–67s band. The frame is `": keepalive\n"` with exactly one newline: a blank line is what *dispatches* an event, and `@microsoft/fetch-event-source` dispatches unconditionally rather than suppressing empty messages, so a second newline would push a phantom nameless event into the SPA's parser. Injected only at a frame boundary, since `aiter_bytes()` yields transport chunks that can end mid-frame (#863)
- **AgentCore's 424 rewrite of a single-flight 409 is relayed back as 409.** The Runtime data plane maps *any* non-2xx from the container to `424 Failed Dependency`, so the container's deliberate "a response is already streaming" reached the SPA as a fatal error rather than the soft "Already responding" notice it already implements. Translated in the proxy rather than the SPA, and gated on `is_session_lease_held` — a 424 is genuinely ambiguous, so a real container failure is never disguised as a conflict (#863)
- **Stop did not reach an in-flight MCP call.** `_mark_session_cancelled` only flipped `session_manager.cancelled`, which StopHook reads at tool boundaries and the stream coordinator reads between stream events — neither regains control while an MCP `tools/call` is running. A Stop pressed during a slow MCP call appeared to do nothing until that call returned on its own (#858)
- **A cancelled turn outlived itself and bricked the whole session.** The `cancelled` flag was never reset on the cached agent, so every later message on that session was refused (#858)
- **The Agent Designer showed `Default (medium)` for an agent saved with a non-default reasoning effort.** `select.value` is a one-time DOM property write that Angular applies before `@for` mounts the options in the same change-detection tick, so the browser found no matching option and fell back to the first. User-reported on boisestate.ai (#849)

### ⚡ Performance

- **AgentCore Memory writes are offloaded off the asyncio event loop.** `AgentCoreMemoryConfig` was built without `batch_size`, which defaults to 1 — so every message appended during a turn (the user message, each assistant message, each tool result) fired a synchronous boto3 `create_event` plus a `sync_agent` on the event loop, from inside the SSE stream generator. Session persistence was the last blocking boto3 caller on the hot path; `stream_coordinator` and the artifact and spreadsheet tools already followed this rule (#859)

### 📦 Dependencies

- Backend: `strands-agents` 1.48.0 → 1.51.0, `strands-agents-tools` 0.5.2 → 0.8.6, `bedrock-agentcore` 1.9.1 → 1.21.0, `aws-opentelemetry-distro` 0.17.0 → 0.19.0, `boto3` 1.43.9 → 1.43.68 (also pinned in the three Lambda `requirements.txt` files) (#857)

### 📚 Docs

- `docs/specs/bedrock-managed-kb-evaluation.md` — evaluates Bedrock Managed Knowledge Base as a replacement for the S3 Vectors RAG pipeline. Evaluation and design only, no code or infra. Grounded in an AWS Price List API query and a live 3-KB probe in dev-ai; the headline finding is that Managed KB carries **no per-KB billing floor**, billing under service code `AmazonBedrockAgentCore` via three consumption SKUs (#856)

## [1.14.0] - 2026-08-11

Feature release with two faces: a **terminal client** — the platform's first interface that isn't the browser — and the first shipped instalments of the cost-effectiveness arc. Conversations now **pin to a microVM**, which cuts steady-state turn latency roughly in half for every session; the prompt-cache observability layer learns to name the `partial_miss` that was hiding 90% of a burned quota behind a green `hit`; and quota warnings gain earlier rungs plus a **per-conversation cost notice**, the signal that would have caught the 2026-08-05 incident ten days earlier. On the correctness side, `isPublic` on a tool finally means something at enforcement time rather than only in the admin picker. **Requires a CDK deploy** — `platform.yml` first, then `backend.yml` and `frontend-deploy.yml`.

### 🚀 Added

- **A terminal client for the platform.** `tui/` is a standalone `uv` project built on Textual 8.2.8, talking to the API-key authenticated `/chat/api-converse` endpoint and distributable on its own via `uvx agentcore-tui`. Streaming SSE with typed, actionable errors mapped from the endpoint's HTTP contract (401/403/429/400/502 and mid-stream failures); live Markdown rendering with delta coalescing, a collapsible reasoning pane, model picker (F2), token/usage status bar, and cancel-in-flight; a curated command palette (F1); config resolved across CLI flags, env, TOML and the OS keyring, degrading gracefully where no keyring backend exists; and `chat` / `login` / `logout` / `status` CLI verbs. Prompt content is redacted from logs unless `AGENTCORE_LOG_CONTENT=1`, and the API key is never logged. Its three manifests are wired into `scripts/common/sync-version.sh` so they cannot drift from `VERSION` (#848)
- **`quota_session_notice`** — a new SSE event fired when a *single conversation* reaches the tier's `sessionNoticePercentage` share of the monthly limit (default 25%, 0 disables). Reads the `totalCost` already denormalized on the session row, so no new aggregation; rendered as its own dismissible chip scoped to the conversation it names, with a durable `session_notice` quota event recorded on first crossing (#845)
- **50% and 75% quota warning rungs** join the tier's soft limit and 90%, tier-configurable via `earlyWarningPercentages` (`[]` opts out). Strictly additive — no tier loses a warning it had. Both signals ride one kill switch, `QUOTA_RUNWAY_ENABLED`, default on (#845)
- **`GET /admin/costs/top-sessions`** — the most expensive conversations for a period, assembled by fanning out over the period's top-cost users rather than scanning, and reporting `usersScanned`/`truncated` so a bounded list never reads as exhaustive. Surfaced as a Top Sessions table on the admin costs page (#845)
- **`partial_miss` prompt-cache status** — splits "read the prefix, wrote the tail" from "read a sliver, wrote the prefix" (write > 3× read against a live entry, TTL-gated so a legitimately cold prefix is not booked as waste). Priced as a full miss minus the tokens the call actually read, and carried through the existing pipeline: `wastedUsd` on the `C#` row, `PartialMiss`/`PartialMissUsd` EMF, `partialMissCount`/`partialMissUsd` session rollups, and the cost-anatomy endpoint and admin page. Adds the platform's first **per-session** alarm ($5 of partial-miss waste in 24h). Rides `PROMPT_CACHE_OBSERVABILITY_ENABLED`; no new flag, no change to any request sent to Bedrock, no backfill (#838)
- **Local-development scripts against a live environment** — `scripts/local-dev/start-app-api.sh` (loopback-bound, refuses a non-loopback bind while the auth bypass is on), `mint-api-key.sh`, `sync-models.sh`, `run-tui.sh`, and a host-side `tui.sh` launcher (#848)

### ⚡ Performance

- **Conversations are pinned to a microVM via runtime session id, cutting steady-state turn latency roughly in half.** AgentCore routes an invocation to a microVM by runtime session id and nothing forwarded one, so AWS assigned a fresh session per call and consecutive turns of one conversation could each land on a cold container. Measured in dev at steady state: unpinned ~7.6s → pinned with a cold agent cache ~4.8s → pinned with a warm one ~3.9s. Most of the win is the **warm container**, which every session gets; the agent-cache hit adds ~19% on top for the subset that can use it. The id is a sha256 of our session id — the runtime's charset and 33-character minimum are not something our session ids reliably meet, and a hash is always valid, stable per conversation, and keeps our identifiers out of an AWS-side one. Kill switch `AGENTCORE_RUNTIME_SESSION_AFFINITY_ENABLED=false` (#841)
- **Turns carrying artifact tools can now use the agent cache.** `get_agent` bypassed the cache for *any* `extra_tools` — a stand-in for "this agent captured something the key doesn't describe", true for two builders and false for the rest. The blanket predicate reached 76% of sessions and 95% of spend, making every one of those turns pay a full `initialize()` plus an AgentCore Memory restore. Narrowed to a predicate over what a turn actually captured, starting with `create_artifact` alone. The MCP App dispatch paths, which call `get_agent` with no injected tools but the same cache key, now read the slot without ever seeding it, so an App call can't strand later real turns on a cached agent that lacks the tool. Kill switch `AGENT_CACHE_INJECTED_TOOLS_ENABLED=false` restores the blanket bypass exactly (#839)

### 🐛 Fixed

- **`isPublic` on a tool was listing-only and granted nothing.** It was read by exactly one function — the tool picker's `_compute_granted_by` — while every enforcement path resolved access from role `grantedTools` alone. A public tool granted by no role therefore listed for everyone and then failed at use: agent tool bindings raised a hard `AgentBindingBlockedError` refusing the whole turn, schedules and "Run now" dropped it silently, and `ToolAccessService` held a second, narrower copy of the same rule. Only `"*"` holders were unaffected, so it read as a permissions misconfiguration rather than a bug. In production this stranded `create_word_document`, `create_powerpoint_presentation` and `excalidraw` — all `isPublic: true`, all granted by zero roles — including on public marketplace agents that bind them. Every gate now routes through one `AppRoleService._tool_grant_set` (role grant ∪ public tools), backed by a `get_public_tool_ids()` TTL snapshot sharing its catalog read with `get_all_tool_ids()`. The public set is unioned at the predicate rather than merged into `UserEffectivePermissions`, whose `tools` list reaches the model's `toolConfig` where an order flip re-writes the prompt-cache prefix (#852)
- **One leading space silently downgraded delegated identity to anonymous.** A pasted `token_exchange_audience` reached DynamoDB 37 characters long; the token service compares against its per-client allowlist ordinally and refused every exchange. The tool still appeared to work — the endpoint it called allows anonymous access, so the request simply went unauthenticated and returned plausible results. A before-validator on `ToolDefinition.token_exchange_audience` now strips surrounding whitespace and maps blank to `None`; blank → `None` matters as much as the strip, since an empty string reads as "exchange configured" and would send an empty audience (#804)
- **Auth-mode validation held on create but not on update.** `update_tool` never considered `token_exchange_audience` — absent from `needs_existing`, from the pre-validation trigger, and from the preview `ToolDefinition` handed to the validator — so an edit could leave a tool with an audience plus `forward_auth_token`, or an audience with MCP auth type `aws-iam`. Both outcomes are a broken tool rather than a disclosed secret, but a rule the UI implies was checked and wasn't is worse than no rule (#804)
- **The AgentCore Runtime construct was one environment variable over the hard limit.** `AWS::BedrockAgentCore::Runtime` accepts at most 50, the construct sat at exactly 50, and #845's `QUOTA_RUNWAY_ENABLED` made 51 — breaking the dev Platform Stack deploy. CloudFormation enforces this at changeset validation, not at `cdk synth`, so tsc, jest and CI were all green on the PR that broke it. The variable is removed; the kill switch is unaffected because `quota_runway_enabled()` reads `os.environ` and defaults on (#847)
- **Three dashboard widgets queried a log group nothing ever wrote to.** The inference construct declared `/aws/bedrock-agentcore/runtimes/<prefix>`, which holds 0 bytes in dev while the service's own group holds 229 MB. Empty results read as "no errors" / "no traffic" rather than as a broken query — so #697's `cacheStatus` widget had never shown data and #838 copied the pattern. AgentCore names the group after the AWS-assigned runtime *id* plus the endpoint qualifier, so it is only knowable from the Runtime resource; it is now exposed as `runtimeLogGroupName` and threaded to the prompt-cache construct. The phantom `LogGroup` and its retention policy are dropped (#843)
- **`QuotaTierUpdate` silently dropped `softLimitPercentage` and `actionOnLimit`**, which the SPA's tier edit form had been sending all along (#845)
- **Two local-dev scripts tripped the `SKIP_AUTH` CI guard** — six matches across comments, error messages, and the very patterns they use to *detect* the bypass in a developer's `.env`. Neither script set it, so the guard's intent was never violated, but the match is real. Fixed in the scripts rather than by excluding `scripts/local-dev/` from the scan, which would trade a permanent hole for a cosmetic problem. The new character-class pattern also matches `SKIP_AUTH = true` with spaces, which the previous literal missed (#848)

### 🏗️ Infrastructure

- `runtimeLogGroupName` exposed from the inference construct and threaded to the prompt-cache observability construct, which moves into the compute-wiring phase to receive it. Retention on the real, service-created group is unmanaged — a live cost item tracked as a W5 follow-up (#843)
- New `PartialMiss`/`PartialMissUsd` EMF metrics, a partial-miss dashboard widget, and a per-session partial-miss alarm on the `AgentCoreStack/PromptCache` namespace (#838)

### 🔧 CI/CD

- `infrastructure/test/runtime-env-var-limit.test.ts` asserts the Runtime env-var count stays at or under 50, logs remaining headroom every run (currently **0 free**), and deliberately synthesizes the worst case with `tokenExchange` enabled — without it the test counts 47 while prod and dev deploy 50, and the guard would report headroom no real environment has (#847)

### 📚 Docs

- `docs/one-pagers/cost-effectiveness-roadmap.md` — the plan of record over the whole spec arc, with W1–W5 workstreams and G0–G3 gates (#837)
- `docs/specs/compaction-over-threshold-cache-spiral.md` (#833), `docs/specs/agent-cache-extra-tools-bypass.md` (#834), compaction v2's versioned frozen prefix segments (#835), and the document-context-offload spec with its adversarial validation and eval design (#836)
- `docs/one-pagers/fleet-prefix-spend-anatomy.md` plus `backend/scripts/scan_fleet_prefix_spend.py` — measures where model spend actually goes across all conversations (#846)
- The G1 read recorded: #834's cost thesis is **disproven**, and post-merge verification splits the latency win between warm container and reused Agent, correcting an earlier over-claim in the chat proxy's own comment (#842, #844)
- `AGENTCORE_GATEWAY_TOKEN_EXCHANGE_PLAN.md` corrected — the Gateway does not perform the exchange (#832)
- The 1.13.0 claim that reaping a microVM risks context loss is corrected; history restores from AgentCore Memory at agent init (#831)

### 🧪 Test Coverage

- `tui/tests/` (1,400+ lines, 143 tests) — no network required, via `httpx.MockTransport` plus Textual's `run_test` pilot
- `test_quota_runway.py` (294 lines) plus `quota_incident_cost_curve.json` (433 lines) — replays the 2026-08-05 incident session's own 105 recorded cost rows through the ladder. The result corrects the spec: the session notice fires on 2026-08-01 as predicted, but the 50%/75% rungs land a day later than §3 expected and buy only ~6 hours over today's 80%. The runway comes from the per-session signal
- `test_public_tool_grants.py` (216 lines) — verified to fail 8 of 15 against the prior behaviour; the 7 that pass either way are the deny, wildcard and catalog-error cases that must stay invariant
- `test_prompt_cache_observability.py` (+236), `test_metadata_cache_derivation.py` (153), `test_cost_anatomy_partial_miss.py` (92)
- `test_chat_service.py` (+172) and `test_injected_tool_cache_eligibility.py` (77) for the agent-cache predicate; `test_runtime_session_affinity.py` (89)
- `test_update_auth_mode_validation.py` (138) — four of six confirmed to fail without the fix, including the mirror case that shows the gap ran in both directions; `test_token_exchange_audience.py` (76), including survival through the DynamoDB round trip

## [1.13.0] - 2026-08-02

Feature release built around two things that were quietly costing us. A published Agent listing stops being a dead end — authors can **ship an update to a live listing** while the approved version keeps serving, instead of taking their Agent off the shelf to fix a typo. And the AgentCore Runtime's **idle reaper is armed again**: a `/ping` handler that refreshed its own idle timestamp on every poll had kept every microVM alive for its full 8-hour `maxLifetime` since May, which measured out to 73% of the platform bill. Alongside those, three Lambda images that had been failing at import on every invocation are fixed — scheduled KB sync and document ingestion both come back — and the DynamoDB GSI limit that took production down on 2026-08-01 now has a pre-merge CI guard. Backend and frontend deploy only; **no CDK deploy, no data migration**.

### 🚀 Added

- **Authors can submit an update to a published listing.** The listing state machine gains `published → in_review`, and the approved snapshot keeps serving for the whole review — approval remains the only edge that changes what users get. A submission made over something already on the shelf records its origin (`AgentListing.submittedFrom`), so cancelling an update no longer reads as a withdrawal request and no longer parks a delist nobody asked for in the admin queue. `AUTHOR_TARGET_STATES` deliberately does not gain `published` (#828)
- **Pre-merge guard for DynamoDB's one-GSI-per-`UpdateTable` limit** — `infrastructure/gsi-inventory.json` (synth-generated, committed) plus `scripts/release/check-gsi-update-limit.mjs` and `.github/workflows/gsi-update-limit.yml`, which fail any PR into `main` where a table existing on both sides needs more than one index operation. New tables (`CreateTable`) and dropped tables are exempt; creations and deletions are counted together. `infrastructure/test/gsi-update-limit.test.ts` fails if the inventory drifts from the CDK code (#823)
- **`taken_down → private`**, so `delete_assistant`'s refusal names a transition that actually exists. The route out was previously `taken_down → in_review → private` — walkable by the author alone, so the missing edge protected nothing and only taxed admins with a junk review-queue entry per delete (#824)

### ✨ Improved

- **The agent launch card drops what the user was already told.** Capability chips (duplicated from the detail page) and the "Ready to run for you." confirmation are gone, along with `capabilities` on the view model; the footer bar now renders only for a blocked verdict or the Agent details link. Attribution reads "By &lt;name&gt;" rather than a bare name, with a verified publisher still outranking `ownerName` (#825)

### ⚡ Performance

- **AgentCore microVMs are reaped when idle instead of running to `maxLifetime`.** `/ping` returned a fresh `time_of_last_update` on every ~2s poll, so reported idle time never exceeded ~2s and the 900s `idleRuntimeSessionTimeout` could never fire. The payload moves to `apis/inference_api/runtime_health.py`, which reports `HealthyBusy` during a turn and `Healthy` with a **frozen** timestamp once idle. Measured in prod: mean microVM life stepped from 21.5–33.6 min to 488–496 min at the deploy of #338; July burned 71,954 microVM-hours at 1.23% CPU utilization for 9,568 turns. **Operators:** this shrinks the warm-microVM pool, so cold starts become more common; conversation history is unaffected, since it restores from AgentCore Memory at agent init independently of the microVM (#827)

### 🐛 Fixed

- **Document ingestion and scheduled KB sync were failing 100% of invocations.** `apis/shared/timestamps.py` is imported by `documents/ingestion/status.py` but was never COPYed into `Dockerfile.rag-ingestion` or `Dockerfile.kb-sync`, so both containers died at import before any handler ran — dev since ~2026-07-27, prod since the 2026-08-01 18:46 UTC deploy. Nothing surfaced it: S3 events fired, the crawler staged its markdown, and documents simply sat at `uploading` forever. Two more closure gaps of the same shape are closed (kb-sync missing `assistants/` + `dynamo_errors.py`; scheduled-runs missing `errors.py`, `storage/`, `observability/`) (#826)
- **The agent store and admin problem-report queue no longer 500 when a GSI is absent.** An absent index is a legitimate transient deploy state — CloudFormation reports success while a GSI is still `CREATING`, deploys roll back, and `platform.yml`/`backend.yml` can land out of order. Both reads now log at WARNING with the index name and return an empty result with no cursor. The match is deliberately narrow (error code *and* message shape) so malformed key conditions and throttling still fail loudly; `DueSyncIndex` is left loud on purpose, and writes are untouched (#822)
- **The submit dialog showed the author the wrong category.** The listing's category was preselected into `category()` but the select rendered `Administration` — the first option. `[value]` on the `<select>` was applied before its `@if`-gated options existed, so the browser dropped it; binding `[selected]` on the options cannot lose that race. Display-only — submissions always sent the correct shelf — but an author who wanted `Administration` saw it already selected and submitted something else (#828)
- **An update no longer silently undoes a D12 reattribution** — an author's silence on `publisherId` keeps the listing's current publisher instead of resolving back to their individual profile (#828)
- **`heroBookmark` had nothing to resolve to** on the Pinned page's empty state. `pinned.page.ts` imported `provideIcons` and `heroBookmark` without calling either, and the SPA registers icons per-component (#815)
- **`_ROLE_GATED_KINDS` documented a rule the loop re-stated as a literal.** The constant now carries the pairs and the loop reads it, so the two can no longer drift (#815)

### 🔒 Security

- **Ten `py/log-injection` findings closed** against the 1.12.0 delta. Path parameters (`agent_id`, `role_id`, `target_id`, `report_id`, `actor_user_id`) and exception text in the marketplace, audit and role-pin code now pass through the existing `scrub_log` (`apis/shared/security/log_sanitize.py`) before reaching a log message — a percent-encoded `%0A` survives URL decoding, and most sites sit in `except` blocks where the value was never validated. `tool_filter.py`'s duplicate of the flagged warning is fixed too, though CodeQL reported only one (#815)

### 🔧 CI/CD

- `gsi-update-limit.yml` runs on PRs into `main` only — the sole branch exposed to the aggregate. Diffs two committed JSON files, so no `npm install` and no CDK synth (#823)
- `scripts/build/build-one.sh` hash inputs kept in lockstep with the Dockerfile COPY sets, so the content-hash tag notices future changes to the newly-copied paths (#826)

### 📚 Docs

- The `cutting-a-release` skill gains a §1 prerequisite covering the GSI limit, why an incremental environment cannot reveal it, how to split a release, and the recovery mechanics — including why PR 2 must not be stacked on PR 1 (#823)
- `docs/specs/agent-version-snapshots.md` documents the `published → in_review` edge and the cancel-derivation rule (#828)

### 🧪 Test Coverage

- `test_runtime_health.py` (268 lines) — ping contract, busy/idle transitions, and the pure-ASGI middleware's `try/finally` spanning the streamed SSE body rather than the handler call
- `test_dynamo_missing_index.py` (352 lines) — missing-index degradation across both accepted error codes (real DynamoDB raises `ValidationException`, moto raises `ResourceNotFoundException`)
- `test_lambda_image_imports.py` (216 lines) — walks each image's real import graph from its handler entrypoints and fails on anything not COPYed. Deliberately does not distinguish module-level from function-local imports; a module-level-only check passes the very bug #826 fixes
- `test_agent_listing.py` (+226), `test_agent_listing_state_machine.py` (+105) — the update path, and `test_every_refusal_names_a_transition_the_machine_allows`, which derives each refusal's advice from `ALLOWED_TRANSITIONS`
- `test_log_sanitize.py` (73 lines); `submit-listing-dialog.component.spec.ts` asserts the **rendered** select rather than the signal, which is how the category bug survived a test block named for the behaviour

## [1.12.3] - 2026-08-01

Frontend patch. Stops the Memory Spaces kill switch from surfacing an error dialog while it does its job. No backend, infrastructure or configuration changes.

### 🐛 Fixed

- **A `404 /memory/spaces` error dialog appeared on every page load** in environments where Memory Spaces is turned off. The 404 is deliberate — `MEMORY_SPACES_ENABLED=false` makes the whole surface return 404 so the feature can be hidden without being removed, and `MemorySpaceService` already reads that as "feature unavailable" and drops the nav entry. But `error.interceptor` toasts every non-401 unless a request opts out, and `MemorySpaceApiService` never did, so the feature hid itself and then announced it. `SUPPRESS_ERROR_TOAST` is now set on all fourteen Memory Spaces requests via a shared `requestContext()` helper, matching the existing `FileSourceService` idiom. Applied service-wide rather than to the list call alone: a disabled environment 404s every endpoint, and a deep link to a space detail page never calls `list` (#819)

### 🧪 Test Coverage

- New `memory-space-api.service.spec.ts` — table-driven assertion that every method sets `SUPPRESS_ERROR_TOAST`, plus guards that the pre-existing `params` and `responseType: 'blob'` options survived being merged with `context`

## [1.12.2] - 2026-08-01

Second half of the 1.12.1 deploy split. Restores the GSI that release deferred, completing 1.12.0's infrastructure. No application code changes.

### 🐛 Fixed

- **`AgentReportsIndex` is restored**, reverting 1.12.1's temporary removal byte-for-byte — the index definition never changed, and `infrastructure/lib/constructs/rag/rag-data-construct.ts` is back to matching `develop` exactly. With `AgentDirectoryIndex` created and `ACTIVE`, this update adds a single GSI and stays inside DynamoDB's one-create-per-`UpdateTable` limit
- **The admin problem-report queue works again.** It had returned 500 since 1.12.0, because `apis/shared/assistants/reports.py` queries this index and the 1.12.0 deploy that would have created it rolled back. User-submitted reports were written throughout and none were lost — only the admin view that reads them was unavailable

## [1.12.1] - 2026-08-01

Deploy hotfix. 1.12.0's `platform.yml` deploy failed and rolled the PlatformStack back, leaving production running 1.12.0 code — the backend and frontend deploys both succeeded — on 1.11.1 infrastructure. This release makes the CDK deploy land. No application code changes.

### 🐛 Fixed

- **The 1.12.0 PlatformStack deploy adds two GSIs to the existing assistants table in a single CloudFormation update**, and DynamoDB's `UpdateTable` permits exactly one GSI create or delete per call — so the update failed on `RagData/RagAssistantsTable` and rolled back every other resource with it, including the new audit-log table. `AgentDirectoryIndex` and `AgentReportsIndex` reached `develop` in separate merges and so got a platform deploy each; the release collapsed them into one update against an environment that had neither. `AgentReportsIndex` is deferred to 1.12.2 so this deploy carries a single GSI addition — it is restored, unchanged, in that release. The limit applies only to an existing table, which is why the brand-new audit-log table's two indexes were never a problem

### ⚠️ Known Issue

- The admin problem-report queue returns 500 until 1.12.2 deploys, because `apis/shared/assistants/reports.py` queries `AgentReportsIndex`. Nothing else regresses: the agent store recovers with `AgentDirectoryIndex` in this release, and audit writes fail open by design (`AuditService` gates on the table env var, so mutations succeed and log rather than error)

## [1.12.0] - 2026-08-01

Feature release that turns Agents from a personal authoring tool into a **governed institutional catalog**. The **Agent Marketplace** ships GA — authors submit, admins review, and the store front, pins, categories, publisher profiles and problem reports are all live — backed by **immutable version snapshots** so what a user runs is the version an admin approved, not the author's current draft. On the governance side, **delegated admin scopes** let a system admin hand out one admin area at a time, and every role mutation now lands in a durable **audit trail**. Two integration paths open up for forks: an AgentCore Gateway can authenticate inbound calls with a **Cognito JWT** instead of SigV4, and the agent can perform an **RFC 8693 token exchange** so downstream APIs serve agent traffic as the signed-in user. The Assistant → Agent rename completes: the Assistant editor is retired and `/assistants` becomes an explainer. Requires a CDK deploy (new audit-log table, a new assistants-table GSI, optional token-exchange secret); no data migration.

### 🚀 Added

- **Agent Marketplace** — the full publication lifecycle for Agents: authors submit a listing from the Designer (with a preflight that names every blocker before submission), admins review/approve/request-changes/take down from a Review queue, and approved Agents appear on a browsable **Discover** store with categories, a curated store front, and a detail page gated on runnability. Backed by a sparse `AgentDirectoryIndex` GSI on the assistants table and a new `apis/shared/assistants/` listing/storefront/category layer; `/agents/*` on app-api and `/admin/agents/*` for review. Default ON with the `AGENT_MARKETPLACE_ENABLED` kill switch (#730, #731, #732, #733, #734)
- **Agent store GA** — the store's only closed door was an `isAdmin()` nav condition while `/agents/discover`, agent detail, `@`-mentions and role-seeded pins were already reachable by any authenticated user. The nav is now gated on the feature flag alone (#755)
- **Immutable Agent version snapshots** — every submission freezes an `AgentVersion` (`VERSION#` child rows under the Agent's partition) capturing instructions, model, tools, skills and memory bindings. The store serves the approved snapshot, and invocation runs it rather than the author's live draft, so an author editing after approval cannot change what users get (#783, #784, #787, #789)
- **Version rollback** — an admin can roll a published listing back to any earlier approved version from the admin Listings page, and roll forward again; the version picker stays reachable after a rollback (#800, #801)
- **Submission diffs for reviewers** — the review queue shows exactly what changed between the last approved snapshot and the submission under review, so approval is a decision about a delta rather than a re-read (#793)
- **`publishedVersion` answers "is what I approved still what is live?"** — a version number rather than a heuristic. The post-approval drift *marker* shipped first (#757), hashing only `assistant.instructions`, and was then removed rather than left dormant: a published Agent is now an immutable snapshot the author cannot reach, so there is nothing to drift. `approvedInstructionsHash` is no longer written and is stripped from viewer responses for listings approved before the change (#757, #787)
- **Agent icons** — authors upload a square 512×512 PNG/JPEG (≤ 400 KB) that renders at all four store sizes. Bytes live in S3 under a content-addressed key (`assistants/{agent_id}/icons/{sha256[:16]}.{ext}`) with the digest doubling as the ETag/cache version; images are always re-encoded, which strips EXIF so a phone photo does not publish its GPS coordinates (#731, #735)
- **Pins and the curated store front** — users pin Agents to a Pinned page, and admins seed default pins per AppRole that resolve live, so a role's members get a curated starting set without a copy being made (#736, #737)
- **`@`-mention** — mentioning an Agent from the composer hands exactly one turn to it; the conversation is not bound to that Agent, and the next unmentioned message is plain chat again. Binding rules live in `apis/inference_api/chat/agent_binding_policy.py` (#738)
- **Problem reports and in-conversation feedback** — users report a problem with an Agent from the store or leave feedback on an Agent directly from the conversation; reports land in an admin queue with a resolve flow (#739, #810)
- **Withdrawal as a request** — an author asks for a listing to be withdrawn rather than unilaterally unpublishing; admins decide, delete respects a pending request, and the withdrawal's origin is recorded (#791, #800)
- **Publisher profiles** — an admin page for the publisher identity attached to listings, with per-publisher eligibility (#795)
- **Delegated admin scopes** — a system admin can grant one admin *feature area* at a time (16 scopes: costs, quota, fine-tuning, models, tools, skills, connectors, file sources, export targets, marketplace, users, system prompts, user menu links, roles, auth providers, audit) as a new `grantedAdminScopes` axis on `AppRole`. `admin.roles`, `admin.auth_providers` and `admin.audit` are permanently non-delegable; there is deliberately no wildcard. Enforced on admin routes, exposed over the API, and rendered as real checkboxes in the roles form and the admin console nav (#768, #769, #770, #774, #775, #780)
- **Administrative audit trail** — role create/update/delete/sync and denied role mutations are written to a new durable audit-log table with actor and recent-activity indexes and a TTL, surfaced on an admin Audit page with month-scoped browsing (#808)
- **AgentCore Gateway inbound auth via Cognito JWT** — a Gateway can be created with `CUSTOM_JWT` inbound auth (`CDK_GATEWAY_INBOUND_AUTH=jwt`) and the agent forwards the signed-in user's token to it, so Gateway targets can act per-user instead of behind a single SigV4 identity. Defaults to `iam`; see the breaking-change note below (#778)
- **RFC 8693 token exchange** — the agent can trade the signed-in user's Cognito access token for a JWT issued by a token service the organization already runs, so existing internal APIs serve agent traffic as the user with no change on their side. Entirely optional and additive: unset `CDK_TOKEN_EXCHANGE_URL` and no resources, permissions or env vars are created. Tokens are cached per (user, audience) (#803)
- **Docs-site landing page redesign and product roadmap** (#805)
- Agent store surfaces — an Agent launch card in place of the assistant card, a storefront-style Discover page, and a list view on My Agents (#767)
- A share dialog that is the single surface for an Agent's reach — visibility, collaborators and listing state in one place (#802)
- Loading state on the Agent Designer form (#729)
- The Knowledge base section matches its sibling cards, and the sidenav "New" badge uses the brand ember (#813, #802)

### ⚠️ Changed

- **The Assistant editor is retired.** `/assistants` is now an explainer page for the rename rather than an editor, and the nav carries one noun. Assistant *records* are untouched — the Agent Designer reads and writes the same data — but the old authoring surface is gone, so `AGENTS_ENABLED=false` is now an outage switch rather than a fall-back to the previous UI (#758, #760, #782, #785, #809)
- **`CDK_GATEWAY_INBOUND_AUTH` cannot be changed on an existing Gateway.** AgentCore rejects an authorizer change on a live Gateway (`Authorizer type cannot be updated for an existing gateway`), and neither the CloudFormation resource schema nor `cdk diff` predicts it — the failure appears mid-deploy. The default stays `iam`; moving an existing deployment to `jwt` requires a new Gateway plus target re-registration and a cutover (#779)
- **Forks with SigV4 Gateway callers must not switch to JWT** without migrating those callers — a Gateway accepts exactly one authorizer type, so there is no "either SigV4 or JWT" mode (#778)
- The `limits` (degraded) Agent runnability state is removed — it was unreachable and contradicted the block-only binding model; every gap already resolved to `blocked` (#762)
- Publishing an Agent now requires PUBLIC visibility, and authors can go public directly from the submit dialog instead of bouncing to settings first (#781)
- Marketplace copy drops the internal "shelf" and "reviewer" vocabulary (#809)
- Locked pin seeds now cost an admin something rather than counting against a user cap (#763)
- `@`-mention turns are marked on the cost row (`agentSwitched`) so a deliberate agent swap is distinguishable from a prompt-cache regression (#765)

### 🐛 Fixed

- **Chat was completely down on any deploy carrying the `@`-mention cost work** — `StreamCoordinator.stream_response()` forwarded `turn_agent_id` from inside its own body but never accepted it as a parameter, and `ChatAgent` passes it on *every* turn, so every request 500'd in the container and surfaced as an AgentCore 424 (#771)
- **A session's conversation forked when an `@`-mention ran** — the agent cache keys on configuration, so a mention builds a second `Agent` with its own session manager; both wrote the same DynamoDB row and the model answered "not in history" for messages the user could see. History is now aliased across manager instances (#750)
- **Compaction state moved backwards for the same reason** — it is now re-read per turn instead of loaded once at `initialize()`, which never re-runs on an agent-cache hit (#761)
- **Timestamps were emitted as `2026-07-27T05:09:55+00:00Z`** — an offset *and* a `Z`, which is not valid ISO 8601 and which `new Date()` rejects. Every SPA formatter fell back silently, so the agent detail page showed "Last updated —" on an agent edited minutes earlier and admin Reports showed "recently" for every report ever filed (#772)
- **API-key requests were denied every model** — `/chat/api-converse` built its user with a hardcoded `roles=["user"]` placeholder, which matches no AppRole, fell through to `default` (which grants no models in prod) and 403'd regardless of the caller's real grants. The owner's roles, email and name are now read from the Users table per request, which also stops quota and cost being charged to a synthetic `{user_id}@api-key` identity (#796)
- **The agent detail page never loaded its agent** — broken since marketplace phase 3 (#740, #742, #743)
- **~2,500 false "tool not found" warnings a day in production** — `ToolFilter` knew three tool classes and warned on anything else; context-bound tools are a fourth, appended after filtering, so every enabled one warned and then worked fine, drowning the one genuine signal that branch exists to give (#794)
- Cache-TTL classification measured the gap to the immediately-previous call instead of the last call with the *same* prefix, so interleaved prefixes (exactly what an `@`-mention creates) booked unavoidable re-writes as `miss_avoidable` waste (#754)
- Deleting an Agent left its entire `VERSION#` snapshot history in the table permanently (#792)
- Four version-snapshot gaps found in end-to-end testing (#799)
- The reviewer is now told when a listed Agent is unopenable, and why a submission diff is missing (#773, #801)
- The unopenable-Agent warning moved out of the review card's identity column onto its own full-width row — squeezed beside the action buttons it rendered at ~160px across five lines, and a warning the reviewer has to work to read is one they skip (#776)
- The admin roles list shows which roles carry delegated admin power (#807)
- A failed category change surfaces an error banner instead of failing silently (#795)
- The audit page no longer claims a month is empty when the read failed (#808)
- Dialogs dismiss on a backdrop click across the SPA, and the agent feedback dialog scrolls instead of clipping (#811)
- Cross-file state leaks that made `ng test` flaky (#759)
- `test_non_admin_roles_get_403` rebuilt the whole admin app on every Hypothesis example (~50ms × 100 across 130 routes), tripping the 200ms deadline under load and reading as an auth regression (#808)

### 🔒 Security

- Backend security pins bumped: `pillow` 12.2.0 → 12.3.0, plus new pins for `pyasn1` 0.6.4 and `soupsieve` 2.8.4 (#723)
- Frontend and infrastructure transitive vulnerabilities patched via lockfile regeneration; `aws-cdk-lib` bumped to pick up its bundled `fast-uri` fix (#723)
- Uploaded Agent icons are always re-encoded, stripping EXIF (including GPS) before an icon is published institution-wide (#735)

### 🏗️ Infrastructure

- New `{prefix}-audit-log` DynamoDB table — `PK`/`SK`, `ActorIndex` and `RecentIndex` GSIs (ALL projection), PITR on, TTL on `expiresAt`, name published to `/{prefix}/audit/audit-log-table-name` (#808)
- New `AgentDirectoryIndex` GSI (`GSI5_PK`/`GSI5_SK`) on the `{prefix}-rag-assistants` table, sparse — only listed Agents carry the keys (#731)
- New optional `{prefix}-token-exchange-client` Secrets Manager secret, created only when `tokenExchange` is configured and populated out of band (#803)
- `AgentCoreGatewayConstruct` gains a `CUSTOM_JWT` inbound-authorizer path driven by `config.gateway.inboundAuth` (#778, #779)
- New CDK config: `agentMarketplace.enabled`, `gateway.inboundAuth`, and optional `tokenExchange.url` / `tokenExchange.clientId` (#731, #778, #803)

### 🔧 CI/CD

- `platform.yml` accepts `CDK_GATEWAY_INBOUND_AUTH`, `CDK_TOKEN_EXCHANGE_URL` and `CDK_TOKEN_EXCHANGE_CLIENT_ID`; `load-env.sh` threads them into CDK context and validates the authorizer value so a typo fails the deploy instead of silently falling back to `iam` (#778, #803)

### 📦 Dependencies

- Backend: `pillow` 12.2.0 → 12.3.0; new pins `pyasn1` 0.6.4, `soupsieve` 2.8.4 (#723)
- Infrastructure: `aws-cdk-lib` 2.260.0 → 2.262.0 (#723)
- Docs site: `astro` 6.4.6 → 7.1.3, `@astrojs/starlight` 0.39.3 → 0.41.4, `sharp` 0.34.5 → 0.35.3 (#724)

### 📚 Docs

- New specs: `docs/specs/agent-marketplace.md` (superseding the Agent Directory spec), `docs/specs/agent-version-snapshots.md`, `docs/specs/granular-admin-permissions.md`, `docs/specs/AGENTCORE_GATEWAY_TOKEN_EXCHANGE_PLAN.md` (#730, #783, #768, #788)
- Corrected the `@`-mention prompt-cache arithmetic — a mention costs one prefix re-write, not two (#752)
- Weekly kaizen research scan for 2026-07-24 (#719)

## [1.11.1] - 2026-07-24

Patch release fixing Markdown artifact downloads that saved the HTML render wrapper instead of the authored `.md` source. Backend-only, no dependency changes, no CDK deploy — ships via `backend.yml` (artifact-render Lambda). Existing artifacts are fixed on download with no re-storage.

### 🐛 Fixed

- Downloading a Markdown artifact now saves the authored `.md` source instead of a `.html` file of the render scaffolding — Markdown records keep `content_type=text/markdown` but S3 holds the writer's HTML wrapper (raw Markdown base64-embedded in a `<script id="md-src">` block), and the download path served those wrapper bytes verbatim. On `?download=1` of a Markdown record, the embedded raw source is now recovered and served as `text/markdown` with a `.md` extension; if the embed marker is absent (older render / template drift) it falls back to the wrapper bytes as `.html` so the download never fails. Works for existing artifacts — source is already embedded, no re-storage. Preview-panel rendering is unchanged (#726)

## [1.11.0] - 2026-07-24

Feature release adding **two new agent capabilities to chat**: a PowerPoint (`.pptx`) presentation toolset that mirrors the existing Excel/Word tools, and a generic **File Workspace** toolset that lets the agent list, read, and save text files in a conversation's workspace. Both ship as single catalog toggles, off by default. Also fixes Markdown artifacts that rendered as raw source when authored under the default HTML type, and empty "Thinking" blocks that appeared on conversation reload. No new AWS resources, no dependency changes, no CDK deploy required — ships via `backend.yml` + `frontend-deploy.yml`; two new tool catalog entries must be seeded per environment.

### 🚀 Added

- PowerPoint presentation toolset — `create_powerpoint_presentation`, `modify_powerpoint_presentation`, `list_powerpoint_presentations`, `read_powerpoint_presentation`, and `list_powerpoint_layouts` build and edit `.pptx` decks via python-pptx in the sandboxed Code Interpreter; generated files persist to the user-files S3 bucket and appear in the chat Files panel with a download link. One catalog entry ("PowerPoint Presentations", gate key `create_powerpoint_presentation`, off by default) provisions the whole set (#713)
- File Workspace toolset — `workspace_list`, `workspace_read`, `workspace_write` give the agent a generic file surface over the conversation's user-files store: read uploaded text files on demand and save text deliverables (Markdown, CSV, JSON) to the chat Files panel with a download link. One catalog entry ("File Workspace", gate key `workspace_files`, off by default) provisions the set, gated per environment by the `WORKSPACE_TOOLS_ENABLED` kill switch (default ON). Backed by a new `apis/shared/files/workspace.py` module; file records gain a display-only `source` provenance field (#716)

### 🐛 Fixed

- Markdown artifacts authored under the default `text/html` content type now render as formatted documents instead of run-together `#`/`**` source — HTML-typed content that lacks a full HTML document shell is reclassified as Markdown, and the `create_artifact` tool guidance now steers prose deliverables to Markdown mode (#720)
- Empty "Thinking" blocks no longer appear on conversation reload — signature-only reasoning blocks (which some models, e.g. Sonnet 5, emit and persist for API correctness) are kept in the message for the Bedrock signature/prompt-cache contract but are no longer painted as an empty collapsible, matching the live stream parser's guard (#721)

## [1.10.0] - 2026-07-21

Feature release adding **Excel spreadsheet creation and editing to chat** — a four-tool `.xlsx` toolset behind a single "Excel Spreadsheets" catalog toggle, built on a new shared office-document storage module — and fixing the CSP gap that **blocked every MCP App iframe on deployed environments**. Requires a CDK deploy (SPA CloudFront response-headers change); no data migration.

### 🚀 Added

- Excel spreadsheet toolset — `create_excel_spreadsheet`, `modify_excel_spreadsheet`, `list_excel_spreadsheets`, `read_excel_spreadsheet` build and edit `.xlsx` files via openpyxl in the sandboxed Code Interpreter; generated files persist to the user-files S3 bucket and appear in the chat Files panel with a download link. One catalog entry ("Excel Spreadsheets", gate key `create_excel_spreadsheet`, off by default) provisions the whole set (#709)

### ✨ Improved

- Word-document tools refactored onto the new shared `office/_storage.py` module (Code Interpreter + S3 persistence now common to Word and Excel), and all generated office documents render through a generic file-download renderer that replaces the Word-specific one (#709)

### 🐛 Fixed

- MCP App UIs now render on deployed environments — the SPA distribution's CSP `frame-src` never included the `mcp-sandbox.{domain}` origin, so every domained deploy blocked the App iframe with a CSP violation (localhost bypasses CloudFront's headers, which masked it). `PlatformStack` now threads the sandbox proxy origin into `SpaDistributionConstruct`, with a synth-time regression test (#714)

## [1.9.0] - 2026-07-20

Feature release making **Bedrock prompt-cache economics stable and measurable**. Three cache-busting defects in the model-call path are fixed (per-turn history mutation, nondeterministic skill ordering, single-cachePoint fragility), and a new observability layer makes every model call's cache behavior diagnosable: prefix fingerprints and a `cacheStatus` classification on each cost row, an admin Session Cost Anatomy drill-down page, CloudWatch EMF metrics, and a dashboard with alarms. Also fixes chat-input textarea sizing and points the deployed runtime's Word-document tools at the real user-files bucket. Requires a CDK deploy (new dashboard construct + one runtime env var); no data migration.

### 🚀 Added

- Prompt-cache observability per model call — `PrefixFingerprintHook` hashes the three cacheable prefix components (toolConfig, effective system prompt, message history) onto each cost row; write-time `cacheStatus` classification (`first_write | hit | miss_ttl_expired | miss_avoidable | uncached`) with `wastedUsd` for avoidable misses priced from the row's own pricing snapshot; session-row cache rollups (`totalCacheReadTokens`, `totalCacheWriteTokens`, `avoidableMissCount`, `wastedUsd`); `GET /admin/costs/sessions/{sessionId}/calls` admin endpoint; and per-call CloudWatch EMF metrics. Kill switch `PROMPT_CACHE_OBSERVABILITY_ENABLED=false` (default ON) (#697)
- Admin **Session Cost Anatomy** page at `/admin/costs/sessions/:id` — chronological per-call table with color-coded `cacheStatus` badges and prefix-fingerprint diffing that names which hash (tools/system/history) flipped versus the previous call, plus session-level cache summary and a session-id lookup form on the Cost Analytics dashboard (#700)

### ⚡ Performance

- Restored conversation history is now byte-stable between turns — tool-content truncation is driven by a persisted `truncation_anchor` in compaction state instead of a sliding window that re-mutated history every turn, which forced a full prompt-cache prefix re-write (~$2.50/MTok on a 35k–150k-token prefix) nearly every turn (#697)
- Skill records reach the `<available_skills>` system-prompt block in deterministic order (sorted at the repository, RBAC-union, and injection layers), removing a per-turn prompt-cache invalidator (#697)
- Model calls now carry 3 of Bedrock's max-4 cachePoints (toolConfig tail, system tail, last-user-message) so a message-level cache miss still reads the stable tools+system prefix from cache instead of re-writing everything; the added points are gated to models that support them (#697)

### 🐛 Fixed

- Chat input textarea is scrollable once content exceeds its max height, clamps its growth, and resets to its base height after sending (#696)
- The first cache write after a run of below-threshold (uncached) calls is classified `first_write`, not `miss_avoidable` — it no longer inflates the AvoidableMiss/WastedUsd metrics or the Session Cost Anatomy page (#701)
- Word-document tools on the deployed runtime save to the real user-files bucket — `S3_USER_FILES_BUCKET_NAME` is now set on the inference-api Runtime, where its absence made the tools fall back to a literal `user-files` bucket and fail with `AccessDenied` (#702)
- Word-document tools fail fast with a clear "storage is not configured" message when the bucket env var is unset, instead of surfacing a confusing S3 `PermanentRedirect`/`AccessDenied` mid-run (#706)

### 🏗️ Infrastructure

- `PromptCacheObservabilityConstruct` (`lib/constructs/observability/`) — CloudWatch dashboard over the `AgentCoreStack/PromptCache` EMF metrics (cache read/write tokens, cache-efficiency expression, AvoidableMiss, WastedUsd) with a Logs Insights widget grouped by `cacheStatus`, plus console-only alarms on AvoidableMiss and WastedUsd (stricter in prod; `NOT_BREACHING` on missing data so the kill switch stays quiet) (#699)
- `S3_USER_FILES_BUCKET_NAME` added to the inference-api AgentCore Runtime environment (#702)

### 📚 Docs

- CLAUDE.md — prompt-cache determinism/byte-stability contract, the fingerprint-based cache-miss debugging recipe, and a token-cost-effectiveness design tenet (#697, #698)

## [1.8.0] - 2026-07-19

Feature release delivering **Skills v2** — skills are redesigned from tool-binding containers into pure, portable knowledge bundles that Agents load on demand, and for the first time **any signed-in user can author their own**. Skills ship enabled by default. Also completes the session-metadata static-sort-key migration (issue #175 Phases 2–3) with an operator backfill and a GSI-only read contraction, and consolidates the two artifact tool-catalog rows into a single "Artifacts" toggle. **Three backfill scripts must be run per environment** — see [RELEASE_NOTES.md](RELEASE_NOTES.md) deployment notes. No new AWS resources; a CDK deploy is needed only to set the `SKILLS_ENABLED` env var explicitly.

### 🚀 Added

- User-authored skills tier ("My Skills") — owner-scoped CRUD at `/skills/mine/*` over a new user tier in the app-roles table (GSI4-indexed), with bundle file upload, plus a `/my-skills` page and form in the SPA. Every route resolves ownership through `UserSkillService`; a skill you do not own is indistinguishable from one that does not exist (#683)
- Skills selection surfaces — a "Skills" section in the chat model-settings panel listing every skill a user can reach (RBAC-granted catalog skills **union** their own), each with an opt-in toggle, plus **invoke-through**: an Agent shared to an ordinary user resolves its bound skills for them even if they could not select those skills themselves (#684)
- `read_skill_file` progressive-disclosure tool and agentskills.io bundle support — skills are stored as portable S3 bundles with a `SKILL.md` write-through projection, so a skill prefix can be handed to a managed Harness or exported as-is (#681)

### ✨ Improved

- Session listing contracts to a single GSI query once the migration marker is set (issue #175 Phase 3) — the legacy base-table query is skipped after the Phase 2 backfill writes `PK=MIGRATION#session-sk`. Fails open: an absent marker or a GSI error keeps the dual-read path, so the deploy is order-independent and forks that never run the backfill are unaffected. The marker result is memoised only on success, so a container started before the backfill picks up the flip without a restart (#678)
- Static-SK backfill for the cold tail (issue #175 Phase 2) — `backend/scripts/backfill_session_static_sk.py` migrates legacy session rows and removes ghost stubs. Dry-run by default, idempotent, and `--set-marker` refuses to write the completion marker while any legacy rows remain (#677)

### ⚠️ Changed

- **Breaking (conceptual):** skills no longer bind tools. A skill is now instructions + reference files only; `allowedTools` persists as advisory metadata and **never grants a tool**. The skills mode toggle is gone, and the runtime moved to the Strands `AgentSkills` plugin with `agent_type="skill"` kept as a temporary ChatAgent alias. Existing skill rows keep working; their tool lists simply stop granting (#680, #681)
- Artifact tool catalog collapsed from two rows to one — "Create Artifact" and "Update Artifact" are now a single **"Artifacts"** toggle (`toolId` `create_artifact`), which injects both tools at runtime. **Requires `backend/scripts/backfill_artifact_tool_merge.py`** to promote existing role grants, user preferences, and assistant bindings before the retired row is deleted (#689)
- The `skills` RBAC capability gate was removed from the user-facing skills routes. It could not be granted from the admin roles UI — that form builds `grantedTools` from the tool catalog, and a capability id is not a tool — so an admin granting a catalog skill to a role would have found it silently invisible with no in-product fix. Access is now `SKILLS_ENABLED` per environment plus a role's `grantedSkills` per cohort (#692)
- The "My Skills" sidenav entry is hidden pending a navigation decision; the `/my-skills` route, page, and backend surface remain live and reachable by direct URL (#690)

### 🐛 Fixed

- Saving an Agent with an invalid form no longer looks like a click that did nothing — the first invalid control is scrolled into view and focused, with an explanatory toast. Also corrects stale copy on the agent and admin skill forms that still claimed skills carry their own bound tools (#682)

### 🏗️ Infrastructure

- `SKILLS_ENABLED` is threaded into both app-api and inference-api from `config.skills.enabled` (default ON with a `CDK_SKILLS_ENABLED=false` kill switch). No new AWS resources — the skill-resources S3 bucket and app-roles table already exist. Note that deployed containers set no `SKILLS_ENABLED` today, and unset now reads as enabled, so **skills activate on the `backend.yml` deploy, before any CDK deploy** (#685)

### 📚 Docs

- Skills v2 design spec — skills as a pure knowledge primitive bound on Agents (#679)
- Agent Directory spec (#688) and Skill Creator spec (#691) — design documents for unbuilt features

## [1.7.1] - 2026-07-17

Patch release fixing a Word-document save failure in the AgentCore Runtime and advancing the **session-metadata static-sort-key migration** (issue #175) to its write side. Word tools now resolve the user-files bucket's real region instead of pinning to `AWS_REGION`, so `PutObject` no longer fails with `PermanentRedirect`. On the storage side, new sessions are now born with a static sort key and legacy rows self-migrate in place on their next write, structurally eliminating the ghost-row race behind the "Failed to parse session item" warnings and closing the first-turn duplicate-row race. No infra or data migration; ship through `backend.yml`.

### ✨ Improved

- Static-sort-key write path for session metadata (issue #175 Phase 1b) — new sessions are born at a static sort key (`S#{session_id}` + `SessionRecencyIndex` keys) guarded by a real `attribute_not_exists(PK)` conditional put, and legacy rows do a one-time in-place migration to the static SK on their next write. Rows no longer rotate on every message, so the ghost-row race that produced "Failed to parse session item" warnings is structurally eliminated for migrated rows, and the deterministic SK closes the first-turn duplicate-row race the old timestamped SK could not gate. `delete_session` resolves the raw SK via the GSI (catching migrated rows the old reconstruction missed) and soft-deletes in place. The recency index is updated (`SET GSI4`) for active rows and removed for deleted ones (#673)

### 🐛 Fixed

- Word-document `PutObject` no longer fails with `PermanentRedirect` in the AgentCore Runtime — the user-files S3 client pinned its endpoint to `https://s3.{AWS_REGION}.amazonaws.com`, but the runtime's `AWS_REGION` does not reliably match the bucket region and the explicit `endpoint_url` disabled botocore's automatic region redirect. The client now resolves the bucket's true region via `HeadBucket` (`x-amz-bucket-region`, backed by the `s3:ListBucket` the runtime role already has) and drops the hardcoded `endpoint_url`, fixing both the save and the presigned download URL (#674)

## [1.7.0] - 2026-07-17

Feature release adding a full **Word (.docx) document toolset** for the agent and advancing the **session-metadata static-sort-key migration** (issue #175) through its read-side phases. The agent can now create, modify, list, and read Word documents — rendered inline in chat with a download button — behind the `create_word_document` capability toggle. On the storage side, a new sparse `SessionRecencyIndex` GSI plus a dual-scheme union reader let session listing work whether or not a session's base sort key has been migrated, deploying safely in any order. Also bumps `strands-agents` to 1.48.0 to fix an "Agent force-stopped" crash on non-PDF document uploads. Requires a CDK deploy for the new GSI; ships the rest via `backend.yml` + the frontend pipeline.

### 🚀 Added

- Word document tools — `create_word_document`, `modify_word_document`, `list_word_documents`, and `read_word_document`, each running `python-docx` inside a Bedrock Code Interpreter session and persisting to the existing user-files store (S3 + DynamoDB). Injected per-request via `_build_word_document_tools`, gated by the single `create_word_document` capability toggle, and seeded into bootstrap `DEFAULT_TOOLS` as "Word Documents". A new frontend `word_document` inline-visual renderer shows the generated file with an accessible download button (#670)

### ✨ Improved

- Dual-scheme union read for session listing (issue #175 Phase 1a) — `list_user_sessions` now reads the union of legacy (base-table `S#ACTIVE#` sort key) and migrated (`SessionRecencyIndex` GSI) sessions, so a session is visible regardless of migration state. Pagination uses a self-derived value cursor (`{lastMessageAt}#{session_id}`) with no cross-page buffering, and undecodable/legacy cursors fall back to the first page across the deploy boundary. No writes change and no row migrates in this phase (#667)

### 🐛 Fixed

- Session listing degrades to legacy-only when `SessionRecencyIndex` is absent — the Phase 1a reader caught only `ResourceNotFoundException` (what moto raises), but real DynamoDB raises `ValidationException` ("The table does not have the specified index") for a missing GSI, so a 1a backend deployed ahead of the CDK GSI would 503 instead of degrading. The catch now also handles the scoped `ValidationException`, restoring order-independent deploys (#669)
- "Agent force-stopped" on non-PDF document uploads — auto prompt caching appended its `cachePoint` after the last user message's content, so any turn attaching a `.txt`/`.docx`/`.csv`/… document sent `[text, document, cachePoint]` and Bedrock's Anthropic adapter rejected it with `messages.N.content.M.type: Field required`. Bumping `strands-agents` to 1.48.0 places the cache point before the first non-PDF document block instead (upstream issue #1966); every placement verified live against ConverseStream (#668)
- Restore-time content-block sanitizer — `TurnBasedSessionManager` now drops empty/typeless content blocks from restored history that could trigger Bedrock ConverseStream `messages.N.content.M.type: Field required` on resume (#670)

### 🏗️ Infrastructure

- New sparse `SessionRecencyIndex` GSI on the sessions-metadata table (`GSI4_PK=USER#{id}`, `GSI4_SK={lastMessageAt}#{session_id}`, projection ALL) for newest-first active-session listing once the base sort key becomes static (issue #175 Phase 0). Adding the index is a no-op until rows populate its keys, so it deploys safely ahead of any code change; IAM is already covered by the `SessionsMetadataAccess` `index/*` wildcard (#666)

### 📦 Dependencies

- `strands-agents` 1.47.0 → 1.48.0 (cachePoint-before-document fix, upstream #1966) (#668)

## [1.6.1] - 2026-07-16

Patch release fixing two agent-invocation regressions. Agents bound to a Mantle-provider model (e.g. `openai.gpt-5.4`) no longer misroute to Bedrock and fail with "invalid model identifier" — the invocation path now backfills the model's registered `provider` server-side. And interrupt-resume turns (OAuth-consent or tool-approval flows, most visibly "connect to Gmail") no longer 500/424: `effective_enabled_tools` is now bound on the resume branch. No infra or migration; ship through `backend.yml`.

### 🐛 Fixed

- Agent-bound invocations resolve the model provider correctly: agent (assistant) bindings persist only `model_id`, so an agent bound to a Mantle model resolved to `provider=None` and misrouted to Bedrock ConverseStream, which rejected it with "The provided model identifier is invalid" even though the same model works from normal chat. `_resolve_model_settings` now also returns the model's registered `provider` and the invocation path (plus the app-tool-call / app-context-update rebuild paths) backfills `effective_provider` from it — fixing all existing provider-less bindings with no data backfill. The Agent Designer save payload now also persists the selected model's `provider` so new bindings are self-describing (#661)
- Interrupt-resume turns no longer crash with `NameError: effective_enabled_tools`: on resume (OAuth-gated MCP consent or tool-approval) the `stream_with_quota_warning` closure referenced `effective_enabled_tools` unconditionally, but it was only assigned on the non-resume branch — so the closure raised before its first yield, the inference-api container returned 500, and the Runtime translated it to a 424 for app-api and the SPA. This broke every interrupt-resume turn since the agent-designer tool-binding refactor (most visibly the "connect to Gmail" OAuth-consent resume). The variable is now bound from the paused-turn snapshot on the resume branch (#662)

## [1.6.0] - 2026-07-15

Conversation-sharing and chat-reliability release. Large conversations can now be shared — their snapshots offload to a new S3 bucket instead of overflowing the 400 KB DynamoDB item limit. **Stop** now actually stops the server-side turn (distributed cancellation over the session lease), and a per-session single-flight lease plus restore-time history repair close a class of bugs where a tab switch or duplicate invocation could permanently brick a conversation. Web sources become removable and editor-manageable, and model RBAC grants written from the model admin page finally take effect. Requires a CDK deploy for the new shared-conversations S3 bucket and IAM grants.

### 🚀 Added

- Share large conversations: snapshot bodies (messages + metadata) offload to a new private `shared-conversations` S3 bucket with a `body_ref` pointer in DynamoDB, so conversations over the 400 KB item limit can be shared. Legacy inline shares still read back with no migration; storage-unavailable surfaces as a friendly 503 (#658)
- Distributed turn cancellation — **Stop** now ends the running server-side turn instead of only the client stream. The app-api `user_stopped` endpoint stamps an owner-scoped `cancelRequestedFor` on the session lease; the inference-api heartbeat (tightened 30s→10s) observes it and cooperatively tears down both the tool loop and the model stream, persisting the partial and releasing the lease. Shrinks the 409-on-resend window from a full turn to ~one heartbeat and halts wasted model/tool spend after Stop (#656)
- Remove a web source: `DELETE /assistants/{id}/web-sources/crawls/{crawl_id}` removes the crawl's sync policy, soft-deletes every page under its root URL (vector + S3 teardown via the existing background cleanup), then hard-deletes the crawl row. In-flight crawls are refused with a 409; a zombie 'running' crawl whose process died stays deletable. Edit-gated (owner or editor) (#648)

### ✨ Improved

- Editors (not just owners) can now start and view web crawls — `start_crawl`, `list_crawls`, and `get_crawl` route through the shared `_require_edit_permission` gate, so the "Add web content" button the SPA already renders for editors no longer 404s; viewers get a clean 403 (#650)

### 🐛 Fixed

- Model RBAC is now single-source-of-truth: the model admin page's role picker writes through to each role's `grantedModels` (mirroring tools/skills) instead of onto a dead `allowedAppRoles` field no access check read, so enabling a model for a role actually grants it. `allowedAppRoles` is derived on read; `can_access_model` and `filter_accessible_models` share one `_grants_access` predicate so a model can no longer be listed by the catalog yet denied on use. Removes the dead `POST /sync-roles` endpoint (#651)
- SSE chat stream stays open across tab switches — `@microsoft/fetch-event-source` `openWhenHidden` is now `true`, stopping the library from aborting and reopening the connection (a fresh `POST /invocations` for the same turn) on `visibilitychange`, which spawned a concurrent backend agent and corrupted tool-pairing history (#653)
- Restore-time tool-use/tool-result pairing repair — `TurnBasedSessionManager._repair_tool_pairing` unconditionally rebuilds a Bedrock-valid history on restore (one result turn per toolUse turn, duplicate/orphaned results dropped, same-role turns merged), recovering conversations already bricked by a "toolResult blocks exceed toolUse blocks" ValidationException. No-op on healthy history (#653)
- Reject duplicate concurrent turns — a per-session single-flight lease at the inference-api `/invocations` chokepoint (atomic conditional write on a `LEASE#{sid}` item) rejects a duplicate turn with 409 so two agent loops can't run against one Memory session; the SPA shows a soft "Already responding" notice instead of a hard error. Resume / max-tokens continuation force-acquire; fail-open on non-conflict DynamoDB errors (#655)
- Guard synthetic error persistence against role-alternation breaks — `persist_synthetic_messages` now drops a synthetic "⚠️ Something went wrong" turn that would land adjacent to a same-role turn, preventing the consecutive-assistant-message amplifier that turned one errored turn into a permanently bricked session (#654)
- Conversation-share operations no longer fail with a generic 500 — the app-api task role is granted DynamoDB access (including the `SessionShareIndex` GSI) on the shared-conversations table it was already wired to via env var, fixing `PutItem`/`Query` AccessDeniedException on share create/list (#657)

### 🏗️ Infrastructure

- New private `shared-conversations` S3 bucket (SSE-S3, versioned) with an SSM param, a `PlatformComputeRefs` entry, the `SHARED_CONVERSATIONS_BUCKET_NAME` app-api env var, and an app-api-only `SharedConversationsBucketReadWrite` IAM grant (#658)
- `SharedConversationsAccess` added to the app-api `coreTables` grant list so the role gets the standard DynamoDB action set on the shared-conversations table and its GSIs (#657)

### 🔧 CI/CD

- Repointed `test_cache_savings.py` storage patch targets to `apis.shared.storage` (the accessor moved; `app_api.storage` is now an empty stub) and gated the compaction integration tests on an explicit `RUN_AGENTCORE_INTEGRATION_TESTS=1` opt-in so leaked env vars no longer make them run order-dependently against invalid credentials (#652)

## [1.5.0] - 2026-07-13

Model-catalog and MCP-admin expansion, plus UI polish. Admins can now discover the tools behind OAuth-gated MCP servers (e.g. the GitHub remote MCP server) using their own vaulted 3LO token, two new curated model cards land (Claude Sonnet 5, GPT-5.4), and the max-output-tokens field goes optional so reasoning/Responses-API models without a fixed cap can be added. Alongside: sticky admin/settings sidebars, a redesigned 404 page, chat-scroll and sticky-nav fixes, a vitest flake fix, and a Docker curl security patch. No CDK deploy, no data migration, no breaking changes — ships via the backend and frontend pipelines.

### 🚀 Added

- Admin tool "Discover" now works against OAuth-gated MCP servers: pass the OAuth provider id and discovery connects with the admin's own vaulted 3LO token (fetched via AgentCore Identity `get_token_for_user`, injected as a bearer), validating the admin's connection and listing the tools their token can see. Previously OAuth-gated servers were refused outright (400) or connected unauthenticated and 401'd. `requires_consent` → 409; unknown provider / forward-auth conflict / oauth2-without-provider → 400 (#639)
- Two curated model catalog cards: **Claude Sonnet 5** (Bedrock, `global.anthropic.claude-sonnet-5`, 1M context, effort-based reasoning, caching on) and **GPT-5.4** (Mantle, `openai.gpt-5.4`, Responses API). Bedrock Claude cards now order most-capable-first and the "Bedrock Mantle" tab sits next to "Bedrock" (#641)

### ✨ Improved

- Max output tokens is now optional on the admin model form — reasoning / Responses-API models (GPT-5.x, adaptive-thinking Claude) that share output with reasoning budget have no fixed cap to enter. `max_output_tokens` is `Optional[int]` end to end; it was only ever a ceiling for the admin-configured `max_tokens` param and is never sent to the provider, so leaving it unset is safe (#643, #644)
- Admin and user-settings sidebar navs are now sticky on desktop, staying in view as the content column scrolls (#632, #638)
- The 404 page was redesigned to match the auth/first-boot screens (frosted glass, animated blobs, graph-paper grid) (#633)
- Chat scroll space is now sized to the pending response and adapts to the shell scroll container, so the last turn spaces correctly (#637)

### 🐛 Fixed

- Mantle `google.gemma-4-*` models 401'd with `access_denied` because Gemma 4 is served only on Mantle's `/openai/v1` path but the Strands SDK routed it to `/v1`. The SDK's OpenAI-path prefix table is now extended with `google.gemma-4-` at build time (lazy, idempotent, guarded); Gemma 3 stays on `/v1` (#641)
- The admin/settings sticky sidebars needed a real shell scroll container to anchor against — the app shell now scrolls on the correct element so `position: sticky` engages (#634)
- Vitest runs now guarantee the Angular JIT compiler is present, stopping the intermittent `PlatformLocation` provider flake in the SPA unit suite (#636)

### 🔒 Security

- Dockerfiles pin curl to `+deb13u*` instead of an exact point release, so the security patch floats with Debian's mirror (which purges superseded point versions on each CVE update) and builds don't break; the digest-pinned base image still provides reproducibility (#645)

### 🔧 CI/CD

- `scripts/common/sync-version.sh` is now portable across GNU and BSD userlands (macOS `sed`/`grep`), so the version bump runs outside the dev container (#631)

### 📚 Docs

- Added the quota cooldown-windows + platform-ceiling spec and committee one-pager (`docs/specs/`) (#635); added a design note proposing `mantleEndpointPath` as a live admin setting (#641)

## [1.4.0] - 2026-07-10

Opt-in MCP user-identity forwarding, plus an admin OAuth-provider repair. A new Cognito Pre-Token-Generation Lambda can copy configured user-pool attributes into namespaced claims on the access token — the only token forwarded end-to-end to MCP servers — so personalized MCP tools can identify the caller. It ships disabled by default (a fork that configures nothing gets zero resources). Also fixes a 502 when adding the first admin OAuth provider. A platform (CDK) deploy is required for the OAuth-provider IAM fix.

### 🚀 Added

- MCP user identity forwarding: an opt-in Cognito Pre-Token-Generation v2 Lambda copies configured user-pool attributes into namespaced claims on the access token forwarded to MCP servers, so personalized MCP tools can identify the caller — no changes to the SPA → app-api → inference-api → MCP path, since the access token was already the token forwarded end to end. Fail-open (any handler error returns the event unchanged, so login is never blocked) and stdlib-only. Enabling requires the Cognito Essentials feature plan plus `CDK_MCP_TOKEN_ENRICHMENT_ENABLED` + `CDK_MCP_TOKEN_ENRICHMENT_CLAIMS`; disabled by default (#627)

### 🐛 Fixed

- Admin "add OAuth provider" (`POST /admin/oauth-providers/`) returned a 502 Bad Gateway on the first provider create. AgentCore's `CreateOauth2CredentialProvider` lazily ensures the default token vault exists, which requires `bedrock-agentcore:CreateTokenVault` (+ `GetTokenVault`) on the caller — grants the app-api task role was missing, so the AccessDenied surfaced as a 502 via the shared AWS-ClientError handler. Both actions are added to the `AgentCoreWorkloadIdentityAccess` statement (#628)

### 🏗️ Infrastructure

- New opt-in `token-enrichment` Lambda (real-code `fromAsset`, attached to the user pool via Cognito `addTrigger` `V2_0`) wired conditionally into `PlatformStack`; the pool's `featurePlan` is pinned to `ESSENTIALS`. Inert unless `CDK_MCP_TOKEN_ENRICHMENT_ENABLED=true` — the committed `cdk.context.json` stays inactive (#627)
- app-api task role: `bedrock-agentcore:CreateTokenVault` + `GetTokenVault` added to the `AgentCoreWorkloadIdentityAccess` statement (scope `token-vault/*` already covered `token-vault/default`; only the actions were missing) (#628)

## [1.3.0] - 2026-07-10

Bedrock Mantle expansion and an API-key endpoint repair. Mantle models gain declarative per-model `apiMode` (Chat Completions vs Responses API) and `region` fields on Strands' `bedrock_mantle_config`, unlocking Responses-only models like `openai.gpt-5.x`; the API-key `POST /chat/api-converse` endpoint — broken in cloud since the BFF/runtime migrations — is relocated onto app-api and now serves the full model catalog including Mantle. Plus Memory Spaces and Scheduled Runs follow-ups. No breaking changes; a platform (CDK) deploy is required for two app-api IAM grants.

### 🚀 Added

- Per-model Mantle API mode + region: admin model records gain `apiMode` (`chat` | `responses`) selecting `OpenAIModel` vs `OpenAIResponsesModel`, and an optional `region` override driving both the Mantle endpoint host and SigV4 token region — Responses-only models (e.g. `openai.gpt-5.x`) now work, and a model can pin inference to its host region independent of where the app runs (#620)
- API-key `/chat/api-converse` now serves the full model catalog: `provider="mantle"` models route through a shared `build_mantle_model` builder (`apis/shared/models/mantle.py`, also used by the agent factory), whose Strands `.stream()` yields the same Converse-shaped events as the Bedrock path so SSE translation and cost accounting are shared (#621)
- The agent can read and keep a Memory Space's `MEMORY.md` index in sync via the reserved `MEMORY.md` slug on `memory_read` / `memory_write` (viewer+ read, editor+ write; the slug is reserved and can't become an ordinary entry) (#614)
- The scheduled-run form targets Agents (the Agent Designer primitive) instead of Assistants; the manual tool picker hides when an Agent is selected (its tool bindings replace `enabled_tools` at invocation), and "Run now" honors the selected Agent (#615)

### ⚠️ Changed

- Scheduled Runs are no longer gated by the `scheduled-runs` RBAC capability — only the `SCHEDULED_RUNS_ENABLED` kill switch remains (404 when off). The surface stays low-key (no nav entry, reachable by direct URL); runs still execute with the caller's own RBAC-allowed tools (#617)
- Mantle inference plumbing moved onto Strands' `bedrock_mantle_config` (the SDK owns the base URL, model-family base path, and bearer-token minting); `mantleEndpointPath` is deprecated (accepted-but-ignored, no stored record breaks) and removed from the admin UI. Gemma 4 is temporarily un-curated pending upstream `google.gemma-` family-prefix routing (#620)

### 🐛 Fixed

- API-key `POST /chat/api-converse` was broken in cloud: app-api proxied it to inference-api, whose AgentCore Runtime data plane only serves `/invocations` + `/ping` (`UnknownOperationException`). The handler is now a self-contained app-api route (validate key → RBAC → Bedrock converse → cost accounting) with no inference-api hop (#621)
- Settings API-key code snippets now resolve a relative `appApiUrl` against the current origin, targeting `<origin>/api/chat/api-converse` — the bare-origin URL missed CloudFront's `/api/*` backend routing and returned a 403 (#621)
- Regular users no longer hit a 403 "Access Denied" toast on page load — the sidenav's background schedules probe tripped the beta-cohort RBAC gate through the global error interceptor; the vestigial probe is also removed (#617)
- Memory Space entries with namespaced slugs (e.g. `people/brian-bolt`) no longer 404 on view/edit/delete — the entry routes use a `{slug:path}` converter so the embedded slash survives routing (#614)

### 🏗️ Infrastructure

- app-api task role: the Bedrock invoke statement gains `bedrock:InvokeModelWithResponseStream` plus all-region foundation-model and account-level inference-profile ARNs, and the project-scoped Mantle statement gains `bedrock-mantle:CreateInference` — both required by the relocated api-converse handler (#621)

### 📦 Dependencies

- Backend: `strands-agents` 1.40.0 → 1.47.0 (and the `[bidi]` extra), added `aws-bedrock-token-generator` 1.1.0 (#619)

### 📚 Docs

- Release workflow consolidated into a single auto-invoked "cutting a release" steering doc + skill, replacing the separate versioning and release-notes guides (#618)

## [1.2.0] - 2026-07-09

Agent Designer completion. Finishes the run-time binding trio (skills join model + tools), makes the chat input honor an active agent's governed bindings, adds a live side-by-side editor preview and model-parameter governance, brings full knowledge-base management into the Designer, and flips the `/agents` API on by default. The Agent Designer nav stays admin-gated Preview; no breaking changes and no migration.

### 🚀 Added

- Skill binding resolution at invocation: an Agent's bound skills now *replace* the request's skills and force `agent_type="skill"` for the turn, each re-checked against the invoking user (`AppRoleService.can_access_skill`) and flag-gated, with design-time validation — completing the model/tool/skill governance trio (tools shipped in 1.1.0). No binding ⇒ the request drives the turn as before (#602)
- Manage an agent's knowledge base from the Agent Designer: the assistant editor's KB section is extracted into a reusable `KnowledgeBaseSectionComponent` and reused in the agent form, replacing the read-only "managed automatically" card with the live document / web-crawl / connector flow — closing the last Agent migration blocker (frontend-only; the ingestion pipeline already keys on the record id and `agentId == assistantId`) (#608)
- Governed model parameters + live editor preview: `binding_validation._validate_model_params` rejects unsupported / locked / out-of-range params against the model's admin `supported_params` (author-facing 400 instead of a silent clamp); a data-driven Parameters subsection sits under the model picker; a new `AgentPreviewComponent` streams the *saved* agent through the real `/chat/stream` path so every binding resolves server-side (#609)
- Chat input reflects governed agent bindings: the model/tool/skill pickers lock to the active agent's bindings (locked read-only chips + "Set by agent" banners), resolved via `agentId == assistantId`. Per-primitive — an agent that binds only a model locks only the model; the rest stay free-select (#603)

### ✨ Improved

- When an agent locks the settings panel, it now shows only the bound tools/skills (`visibleTools` / `visibleSkills`) instead of the full accessible list with the unbound ones greyed out (#606)

### ⚠️ Changed

- The Agent Designer `/agents/*` API now defaults **on** (empty-string-safe kill switch — only the literal `false` disables), matching `scheduled_runs` / `memory_spaces`. SPA nav stays preview-gated (system-admin + "Preview" badge), so user-facing exposure is unchanged — the API just no longer 404s per-environment (#607)
- The Memory Spaces and Scheduled Runs side-nav entries are hidden for now while the Agent Designer is the focus. Their routes, pages, and capability probes are unchanged, so re-enabling is just restoring the nav template blocks (#611)

### 🐛 Fixed

- Chat-input picker locks are now released when starting a New chat: the release ran inside a guard that was false on the freshly-recreated session component, leaving the model/tool pickers stuck from the previous agent conversation (#603)
- The Agent Designer preview's model picker is locked to the agent's bound model (released on destroy) instead of showing the user's global model (#611)
- De-flaked the scheduled-runs cadence re-arm test by freezing the dispatcher clock; it was time-of-day dependent and failed when CI ran in the hour before 9am Boise (#608)

### 🏗️ Infrastructure

- CDK `config.agents.enabled` now defaults on (`!== 'false'` + `?? true` context fallback), mirroring `memorySpaces` / `scheduledRuns`. No new resources — the `AGENTS_API_ENABLED` env var only gates whether `/agents/*` responds (#607)

## [1.1.0] - 2026-07-08

Feature release adding four new capabilities — **Scheduled Runs** (unattended/proactive agent runs), **Memory Spaces** (bindable, shareable markdown memory), the **Agent Designer** (primitive-binding authoring surface), and **Knowledge Base Sync** (scheduled re-index of assistant sources) — plus a chat/session UX overhaul (per-conversation streaming, interrupted-turn persistence, mid-stream session titles). Every new surface is flag-gated; there are no breaking changes and no migration. Scheduled Runs, Memory Spaces, and KB Sync default **on**; the Agent Designer defaults **off**. The three preview surfaces (Agents, Memory Spaces, Scheduled Runs) are nav-gated to system-admins and carry a "Preview" badge.

### 🚀 Added

- **Scheduled Runs** — run an agent prompt unattended on a cadence (daily/weekday/weekly/interval) or on demand, delivered as a session with an unread indicator. New `/schedules` CRUD, `/runs/now`, and `/runs/grant`; gated by `SCHEDULED_RUNS_ENABLED` (default on) plus a new `scheduled-runs` RBAC capability (#558, #560, #561, #562, #563, #564, #565, #578)
- `run_agent_headless` entrypoint: per-owner Cognito bearer mint, server-side SSE drain, runtime session materialization, and an audit-only fail-closed governance floor (#560, #561)
- Revocable headless-grant record (create-on-enable from an attended session, 30-day login TTL) backing unattended run-as-user auth (#561)
- Interval cadence (every N minutes/hours) and "Run now" with app-wide background-task toasts (#578)
- Unread dot on scheduled-run deliveries and a Mark-as-read / Mark-as-unread toggle in the session menus (`POST /sessions/{id}/read` and `/unread`) (#572, #577)
- **Memory Spaces** — named, templated, shareable markdown "second brain" spaces with owner/editor/viewer sharing, loss-free `.zip` export, and a consolidation health pass. New `/memory/spaces` CRUD, `/shares`, `/export`, and `/consolidate`; gated by `MEMORY_SPACES_ENABLED` (default on) (#579, #582, #584, #585, #586, #589, #597)
- Space templates (Blank, Chief-of-Staff, Research-Notebook) and a SPA Memory panel — list/detail/create/share/export/delete (#582, #587)
- **Agent Designer** — an authoring surface that composes an Agent from RBAC-governed primitives (a governed single-select model + uniform `bindings[]` for tool / skill / knowledge_base / memory_space), evolving the assistant store in place. New `/agents/*` surface and `/agents/bindable` catalog; gated by `AGENTS_API_ENABLED` (default off). Legacy Assistants read as Agents via a compat mapping and `/assistants/*` is unchanged (#590, #591, #592, #598, #599)
- Run-time Agent binding resolution, re-checked against the *invoking* user's RBAC with block-on-missing: `modelConfig` override, bound Memory Space prompt injection, and `memory_*` tools (#594, #596, #601)
- **Knowledge Base Sync** — keep assistant KB sources (Google Drive files + web crawls) automatically re-indexed on a schedule (Daily/Weekly/Monthly), with pause/resume, run-now, and reconnect-on-reauth, surfaced as per-source controls on the assistant knowledge page. Gated by `KB_SYNC_ENABLED` (default on) (#542, #543, #544, #545, #546, #547)
- Per-conversation chat streaming: streaming state is now keyed per session, so concurrent conversations no longer cross streams; adds per-conversation scroll restore and a sidebar in-progress dot (#535)
- Interrupted-turn persistence: a stopped or dropped response now persists its partial text, context, and cost/usage metadata, with a reload chip to Continue (`POST /sessions/{id}/interrupt`) (#541, #548)
- Mid-stream session titles via a new `session_title` SSE event, with a shimmer skeleton while the title generates (#540)
- Session options menu (Rename / Share / Save / Delete) on the top-nav title, and the active assistant surfaced as a pill in the top nav (#538)

### ✨ Improved

- Conversation export now defaults to messages only — tool calls, images, and citations are opt-in (#537)
- OAuth call sites forward the connector's admin-configured `customParameters` verbatim, dropping hardcoded vendor baselines so the AgentCore vault key stays consistent across consent and retrieval (#550)
- KB-sync auto-sync control clarified: self-describing verbs, always-visible "Last synced", a "Saving…" indicator, unified skeleton loading, and web-source/document parity (#552, #555)
- Assistant editor groups the Knowledge Base section into a contrasted inset panel; added Google connector (Drive/Docs/Gmail/Calendar) logos (#557)

### 🐛 Fixed

- OAuth consent state is cleared on session switch so an "Authorization needed" banner can't leak onto another conversation (#539)
- Tool card is kept after an OAuth / tool-approval resume instead of being dropped when the resumed stream omits the original `tool_use` block (#532)
- User-sync timestamps normalized to strict ISO 8601 (single trailing `Z`), so admin "Last login" / "Created" dates no longer render as "Never" in Safari (#556)
- Schedule edits can now clear a schedule's assistant or tool restriction via explicit clear flags (a bare `null` was read as "leave unchanged") (#569)
- Client-supplied `enabled_tools` is intersected with the caller's RBAC on the headless paths (schedule create/update, Run now), so a scheduled run can't persist a tool outside the owner's role (#568)
- Scheduled-runs worker lean image made importable (missing `cryptography`/`cachetools`, top-level `agents`/`strands` imports on the delivery path) (#566, #567)

### 🏗️ Infrastructure

- New dedicated `memory-spaces` DynamoDB table (OwnerIndex + MemberIndex GSIs) and content-addressed S3 bucket via `MemorySpacesConstruct` (#582)
- New sparse GSIs: `DueScheduleIndex` and `HeadlessGrantUserIndex` on the sessions-metadata table (scheduled runs), and `DueSyncIndex` on the assistants table (KB sync) (#542, #561, #563)
- Two new lean Lambda images with EventBridge sweeps, both following the platform-as-bootstrap pattern (byte-stable stub + out-of-band image deploy): `Dockerfile.scheduled-runs` (dispatcher + worker, `rate(5m)`) and `Dockerfile.kb-sync` (dispatcher + worker, `rate(15m)`) (#543, #565)
- New feature flags forwarded through `platform.yml`, all empty-string-safe kill switches: `SCHEDULED_RUNS_ENABLED`, `MEMORY_SPACES_ENABLED`, `KB_SYNC_ENABLED` (default on) and `AGENTS_API_ENABLED` (default off) (#553, #554, #561, #593, #597)
- IAM: added `bedrock:ListFoundationModels` / `bedrock:GetFoundationModel` to the app-api task role (admin model list), and granted the kb-sync worker read on the vault's backing OAuth secrets (#549, #571)

### 🔧 CI/CD

- `backend.yml` gains build + API-driven code-deploy jobs for the kb-sync and scheduled-runs Lambda images; nightly image-scan and supply-chain pinning lists include both new Dockerfiles (#543, #565)

### 📦 Dependencies

- New pins in the lean Lambda images only (no core backend or frontend dependency changes): `beautifulsoup4` 4.13.5, `trafilatura` 2.0.0, `lxml` 6.1.1 (kb-sync web re-crawl); `cryptography` 48.0.1, `cachetools` 6.2.4 (scheduled-runs worker); `httpx` 0.28.1, `bedrock-agentcore` 1.9.1, `boto3` 1.43.9, `pydantic` 2.12.5 (shared image runtime)

## [1.0.4] - 2026-07-01

IAM hotfix restoring AgentCore Memory. Both the App API task role and the AgentCore Runtime execution role were missing `bedrock-agentcore:GetMemory`, which `get_memory_strategies()` needs to resolve strategy IDs — breaking the memory dashboard (empty results) and long-term recall (retrieval silently disabled). Ships via the platform (CDK) pipeline; no migration.

### 🐛 Fixed

- Memory dashboard (`GET /memory`, `/memory/preferences`, `/memory/facts`) returned empty lists with a 200: `get_memory_strategies()` → `bedrock-agentcore:GetMemory` was denied on the App API task role, so strategy discovery yielded no namespaces and retrieval was skipped (`app-api-iam-grants.ts`)
- Agent stopped recalling long-term memories: the runtime's `_discover_strategy_ids()` makes the same `GetMemory` call to build retrieval namespaces; the runtime execution role also lacked the action, disabling long-term retrieval while `CreateEvent` writes still succeeded (`inference-api-iam-roles.ts`)

### 🏗️ Infrastructure

- Added `bedrock-agentcore:GetMemory` to the `AgentCoreMemoryAccess` statement on both the App API Fargate task role (scoped to the memory ARN) and the AgentCore Runtime execution role (scoped to `memory/*`); no other actions changed. Validated against the AWS Service Authorization Reference (`GetMemory` = Read on the `memory` resource type)

## [1.0.3] - 2026-06-30

Maintenance patch: CI/CD pipeline cleanup, re-enabled path-scoped auto-deploys, and a dependency/CodeQL sweep. No application code or user-facing behavior changes; upgrade in place.

### 🔒 Security

- Removed unused imports flagged by CodeQL: `Optional` in `agents/main_agent/agent_types.py`, `ssm` in `app-api/app-api-environment.ts` (#526)

### 📦 Dependencies

- **backend:** `joserfc` 1.6.3 → 1.7.2 (`backend/uv.lock`) and 1.6.5 → 1.7.2 (`scripts/backup-data/uv.lock`); remediates Dependabot GHSA-wphv-vfrh-23q5 / CVE-2026-48990 (#526)

### 🔧 CI/CD

- Serialize `platform.yml` and `backend.yml` under one repo-global concurrency group (`deploy-<ref>`) so a CloudFormation deploy and the API-driven backend code deploys can't run concurrently and stomp the same ECS service / AgentCore Runtime / Lambda; frontend stays independent, `cancel-in-progress` stays false (#525)
- Re-enabled push-triggered, path-scoped deploys for platform, backend, and frontend (develop → development env, main → production) after being `workflow_dispatch`-only since v1.0.0; each trigger is scoped to its own surface (#524)
- Extracted duplicated test gates into a reusable `tests.yml`, wired into `ci`, `platform`, `backend`, `frontend-deploy`, and `nightly-deploy-pipeline`; render the reusable test-gate job names statically so skipped single-suite callers no longer show raw `${{ }}` expressions as labels (#524, #526)
- Pruned dead nightly tracks (AI coverage analysis, merge-validation) and orphaned scripts (`ai-coverage-analysis.py`, `promote-ecr-image.sh`); removed the dead `source-project-prefix` input (#524)
- `docs-deploy` now publishes from `main` (was `develop`); fork-gated `docs-deploy` and `release` so forks syncing `main` don't auto-publish or auto-create releases (#524)

## [1.0.2] - 2026-06-29

Second patch on the 1.0.0 single-stack architecture. Headlined by **restoring tool use in assistant chats** (reverting the 1.0.0 knowledge-base-only change), plus a CodeQL security-hardening sweep, remediation of 6 Dependabot alerts, and a nightly-pipeline fix. No migration; upgrade in place.

### ✨ Improved

- **Assistants can use tools again** — reverts the 1.0.0 knowledge-base-only restriction (#382). The inference API no longer forces `enabled_tools=[]` on assistant turns and the "Knowledge Base Grounding / no external tools" directive is removed from the system prompt, so the user's selected MCP/tools flow through to assistant chats again. KB context is still pre-stuffed into the user message and assistant instructions still apply. The editor preview now forwards the owner's enabled tools and renders tool-use cards, matching consumer chat. Assistant chats emit tool-use (and MCP-App) events again (#517)

### 🐛 Fixed

- Nightly coverage pipeline: `test-backend`, `test-frontend`, and `install-frontend` jobs failed with "No such file or directory" after the single-stack refactor removed `scripts/stack-app-api/` and `scripts/stack-frontend/`; repointed `nightly.yml` to the sanctioned `scripts/backend/test.sh`, `scripts/frontend/install.sh`, and `scripts/frontend/test.sh` (behavior preserved 1:1) (#518)

### 🔒 Security

- **HIGH `py/incomplete-url-substring-sanitization`** — `external_mcp_client` now parses the URL host (`urlparse`) and matches an anchored suffix instead of substring-checking the whole URL, so an AWS marker in a path/query/userinfo can no longer trick SigV4 signing into attaching IAM credentials to a non-AWS host (#521)
- **HIGH `js/regex/missing-regexp-anchor`** — `admin-tool.model` parses the host (`new URL`) and anchors the AWS-endpoint regexes (`$`), preventing spoofed-host matches (#521)
- **MEDIUM `py/log-injection`** (24 sites across 16 files) — new `apis.shared.security.scrub_log()` neutralizes CR/LF/control characters; applied to every flagged user-controlled log value (#521)
- **MEDIUM `actions/untrusted-checkout`** — added `persist-credentials: false` to all `inputs.ref` checkouts in `nightly-deploy-pipeline.yml` (#521)
- **WARNING `py/regex/duplicate-in-character-class`** — removed a stray `[` from a `re.VERBOSE` comment that the parser misread as a character class (#521)
- Added regression tests: `TestAwsUrlHostSanitization`, `admin-tool.model.spec.ts` (13 cases), `test_log_sanitize.py` (#521)

### 📦 Dependencies

- **docs-site:** `astro` 6.3.1 → 6.4.8 (reflected XSS via slot name GHSA-8hv8-536x-4wqp, host-header SSRF GHSA-2pvr-wf23-7pc7, spread-attribute XSS GHSA-jrpj-wcv7-9fh9); `esbuild` → 0.28.1 via overrides (dev-server arbitrary file read GHSA-g7r4-m6w7-qqqr)
- **frontend:** `esbuild` → 0.28.1 via overrides (transitive through `@angular/build` 21.2.16; GHSA-g7r4-m6w7-qqqr)
- **backend:** `pydantic-settings` 2.13.1 → 2.14.2 (transitive; `NestedSecretsSettingsSource` symlink traversal / local file read GHSA-4xgf-cpjx-pc3j) (#520)

## [1.0.1] - 2026-06-26

First patch on top of the 1.0.0 general-availability release. Adds the ability to **save a conversation to a connected app** ("Save to…", with Google Drive as the reference export target) and **support for external (cross-account) Route53 hosted zones**. Both additions are additive and off by default until configured; existing 1.0.0 deployments upgrade in place with no migration.

### 🚀 Added

- **Save conversations to connected apps ("Save to…")** — push a full conversation transcript out to a connected app as a native Google Doc, Markdown, or plain-text file. New `apis.app_api.export_targets` package: `ExportTargetAdapter` contract + code-shipped registry mirroring the read-side `FileSourceAdapter` pattern, a `GoogleDriveAdapter` reference target, and a transcript renderer. User routes `GET /export-targets` (catalog with per-connector `connected`/`supportedFormats`/`browsable`) and `POST /sessions/{id}/export` (renders + creates the document via the user's own AgentCore Identity token; `409`→consent, `503`→workload misconfig). Admin `GET /admin/export-target-adapters` + new `OAuthProvider.export_target_adapter_id` mapping; `ExportReceipt` persisted to session metadata. SPA `ExportDialogComponent` + `ExportService`, a "Save to…" action on the conversation list, and an admin connector-form adapter dropdown (#507, #508, #509, #510, #511)
- **External (cross-account) Route53 hosted zones** — new optional `manageDnsRecords` flag (env `CDK_MANAGE_DNS_RECORDS`, context `manageDnsRecords`; defaults to `true`). When `false`, the SPA, ALB, artifacts, and mcp-sandbox origins still attach their custom domain + ACM cert but skip the in-account `HostedZone.fromLookup` + ALIAS/A record creation (which fails when the zone is in another account), emitting `CfnOutput` record-name/alias-target pairs per origin so an operator can create the records by hand. Plumbed through `load-env.sh`, the `platform.yml`/`teardown.yml`/`nightly-deploy-pipeline.yml` workflows, and the deployment docs (#512)

### 🧪 Test coverage

- 1,400+ lines of new export-target tests: `test_export_routes.py`, `test_export_target_service.py`, `test_export_google_drive.py`, `test_export_render.py`, `test_export_target_adapters_admin.py` (backend); `export-dialog.component.spec.ts`, `export.service.spec.ts` (frontend)

## [1.0.0] - 2026-06-24

The **1.0.0 general-availability release** — the platform graduates from beta to a stable, single-stack architecture. The CDK app collapses from nine CloudFormation stacks into one `PlatformStack` with a platform-as-bootstrap code-deploy model; admin-curated Conversation Modes, external file-source connectors and website crawling for assistant knowledge bases, self-service AgentCore Gateway MCP target registration, a curated model catalog with the new Amazon Bedrock Mantle provider, per-turn context attribution, a Starlight documentation site, and a full backup/restore DR toolchain all ship; plus a coordinated security-hardening sweep and remediation of all 22 HIGH Dependabot findings.

### 🚀 Added

- **Per-tool MCP enablement** — scoped tool ids (`toolId::name`) selecting a single tool of an MCP server, with live `POST /admin/tools/{id}/discover` and `POST /tools/{id}/discover` endpoints (#469)
- **Conversation Modes** — admin-curated catalog of custom system prompts (e.g. "Guided Learning", "Concise") that users opt into per conversation; appended to the base system prompt at invocation. Admin CRUD `/admin/system-prompts` + user read `/system-prompts` (name/description only); new `system-prompts` DynamoDB table. Ships enabled (#411)
- **File-source connectors** — import knowledge-base documents from external OAuth providers. Provider-agnostic `FileSourceAdapter` framework + registry with a shipped `GoogleDriveAdapter`; `GET /file-sources`, `GET /connectors/{id}/roots|browse|search`, `POST /assistants/{id}/documents/import` (202); admin connector→adapter mapping (`OAuthProvider.file_source_adapter_id`) + `GET /admin/file-source-adapters`; `Document` provenance fields; SPA `FileSourceBrowserDialogComponent` (#366, #367, #371, #372)
- **Web-sources crawling** — crawl websites into an assistant's knowledge base via `POST /assistants/{id}/web-sources/crawl` + crawl-status endpoints. Robots-respecting, SSRF-guarded, same-domain bounded-BFS crawler (5 MB/page, 15-min budget) with trafilatura→markdown extraction into the documents bucket for the existing ingestion Lambda; `WebSourceDialogComponent` with live discovery polling (#378)
- **Assistant viewer/editor share permissions** — per-user permission levels on shared assistants (editors can edit settings/docs/test-chat but not delete, change visibility, or manage shares); `AssistantSharesResponse.sharedWith` becomes `ShareEntry[]`; `PATCH /assistants/{id}/shares`; per-row "Can view / Can edit" UI + "Editor" badges (#113, #383, #384)
- **Download uploaded assistant documents** from the editor for `complete` docs (#380)
- **Gateway MCP self-service targets** — admins register an externally deployed MCP server as a target on the shared AgentCore Gateway from the admin Tools form: `MCPGatewayConfig` model, `GatewayTargetService` + admin route lifecycle (create-AWS-first / update-reconcile / delete with 409/502 mapping), `GET /admin/tools/{tool_id}/gateway-status`, `protocol=mcp` admin form with Discover-from-server, a `NONE` (public-endpoint) credential type, per-target `lambda:InvokeFunctionUrl` grant/revoke, and runtime catalog-tool expansion to `gateway_<target>___<tool>` ids (#419, #450, #452, #453, #455, #456, #457)
- **Curated model catalog** — one-click add of fully-configured Bedrock models (Claude Haiku/Sonnet/Opus 4.x) with pricing, modalities, per-param specs, role-picker dialog, "Preview & customize" prefill, and per-card light/dark provider logos (#393)
- **Amazon Bedrock Mantle provider** — AWS's OpenAI-compatible surface for open-weight models (qwen, gpt-oss, gemma, deepseek) via a SigV4-presigned bearer token over the OpenAI wire protocol; `GET /admin/mantle/models` browse endpoint (#479)
- **Per-turn context attribution** — native Bedrock `CountTokens` decomposes aggregate `inputTokens` into system / tools / messages partitions, streamed over SSE as `contextBreakdown` and rendered as a "Context: <total>" badge on assistant messages (#428, #430, #431, #433)
- **MCP Apps: refresh-survival** — model-initiated UI resources persist as gzipped HTML in the sessions-metadata table and replay into the messages response so `<mcp-app-frame>` survives a page refresh (#413)
- **MCP Apps: progressive rendering (SEP-1865)** — the App frame mounts early at `content_block_start` and forwards `ui/notifications/tool-input-partial`, so Apps that animate from streaming arguments work end-to-end (#417)
- **MCP Apps: fullscreen display mode** with a promoted title-bar header and reachable consent (#409, #410, #418)
- **Backup/restore DR toolchain** — `scripts/restore-data/` + `restore-data.yml` replay a `manifest.json` snapshot (DynamoDB exports, S3 sync, Cognito IdPs/users/groups, S3 Vectors index) into a deployed `PlatformStack`; SSM-resolved targets, idempotent, `--dry-run`, `skip_cognito_users` (#396, #421, #422, #423, #425, #481)
- **Reproducible dev container** — `.devcontainer/Dockerfile` with every toolchain pinned by sha256/PGP (Python 3.13 / uv 0.7.12, Node 22 / npm 11.2.0, AWS CLI 2.34.40, Docker CLI 29.4.3, CDK CLI, Playwright chromium) (#391)
- **Teardown workflow** — guarded (`DESTROY` confirmation, `workflow_dispatch`-only) full-environment teardown via `cloudformation delete-stack` covering single-stack and legacy multi-stack deployments (#392)
- **Starlight documentation site** under `docs-site/`, deployed to GitHub Pages: Introduction, Local Development, full Deployment section, Architecture Overview with an AWS diagram, Configuration, Features, and an Admin section mirroring the SPA console + an API Keys page; frosted-glass brand theme; standalone `/maintenance` splash (#432, #440, #441, #442, #444, #445, #459, #482, #483)
- **Forward admin OIDC token on MCP tool discovery** via a `forward_auth_token` flag for same-team `AuthType=NONE` Lambda-URL MCP servers (#498)
- **Time-of-message info on hover** over user messages (#5a7180c6)

### ✨ Improved

- Assistant editor + file-connector UX redesigned to the `rounded-2xl` list/form language; connectors surfaced as buttons above the drop zone; knowledge-base "add" groups collapsed into a single inline action row with skeleton chips; OAuth consent started in place from the connector button (#377, #379, #06ef6673)
- Assistant-editor preview tailors chat-input controls (hides voice/settings, exposes file attachments via `file_upload_ids`) (#381)
- `GET /tools/` surfaces each MCP server's individual tools via `UserToolAccess.serverTools` with effective per-tool enabled state (#469)
- Model-settings slide-over and model create/edit form restyled to the canonical admin list/form design tokens, with an edit-mode loading spinner instead of an empty-form flash (#387, #395)
- MCP Apps widget-initiated `ui/message` turns now get the loading indicator and scroll-to-last-user affordances the composer path already had (#505)

### ⚠️ Changed

- **Single-stack CDK architecture (breaking for multi-stack fork migrators).** The nine-stack CDK app collapses into one `${prefix}-PlatformStack`. All per-component CDK feature flags removed (`CDK_FRONTEND_ENABLED`, `CDK_APP_API_ENABLED`, `CDK_INFERENCE_API_ENABLED`, `CDK_GATEWAY_ENABLED`, `CDK_FILE_UPLOAD_ENABLED`, `CDK_ASSISTANTS_ENABLED`, `CDK_RAG_ENABLED`, `CDK_FINE_TUNING_ENABLED`, `CDK_ARTIFACTS_ENABLED`, `CDK_MCP_SANDBOX_ENABLED`) — deploy-everything-always. Backend code now ships out-of-band via AWS APIs, not CFN. Migration documented in `.github/docs/deploy/upgrade-from-multi-stack.md` (#396, #434)
- **SSM `image-tag` contract (breaking for multi-stack fork migrators).** `/{prefix}/{app-api,inference-api,rag-ingestion}/image-tag` changed from a bare tag/short-SHA to a FULL ECR URI; a stale legacy value fails the first `PlatformStack` deploy on CFN pattern-validation. The seed script auto-repairs (#420)
- **Assistant consumer chat is knowledge-base-grounded with zero external tools** — enforced at the inference-API chokepoint (`enabled_tools=[]`) plus a "## Knowledge Base Grounding" system-prompt section. Side effect: no MCP-App `ui_resource` events for assistant chats (#382)
- `analyze_spreadsheet` hard-fails downloads over 25 MB (soft-warns at 10 MB), tunable via `ANALYZE_MAX_FILE_SIZE_BYTES` / `ANALYZE_WARN_FILE_SIZE_BYTES`; checked before S3 GetObject (#397)

### 🐛 Fixed

- File-source calls send the `OAuth2CallbackUrl` header, fixing `CallbackUrlUnavailableError` (503) immediately after a successful connect (#373)
- File-source token resolution uses consent-matched `customParameters` (`force_authentication=True`), fixing spurious 409 "not connected" for connected connectors (#374)
- Gateway `mcpServer` IAM targets require an explicit `iamCredentialProvider`; bare `GATEWAY_IAM_ROLE` was rejected. Agent Gateway client repointed from a hardcoded SSM param to the CDK `/{prefix}/gateway/id` so admin-registered targets reach the agent (#457)
- Managed-models list "ghosting" — stored models with a whole-number float `thinking.default` (DynamoDB Decimal roundtrip) failed validation on read and were silently skipped; validator now accepts them; adds a delete-confirmation modal + list loading state (#394)
- MCP Apps: inner iframe collapsed to the 150px replaced-element default (CSSOM 100%-height chain); fullscreen overlay rendered behind chrome / mis-sized (`z-index:9999` fixed iframe; entry-animation `transform` no longer traps the fixed overlay); `<meta>`-vs-header CSP mismatch blocked `eval` Apps; `ui/message` rejected spec-compliant content arrays; a single transient TLS blip on MCP client start failed the whole agent build (now retried 3×) (#409, #410, #412, #414, #503, #504)
- File-upload duplicate-document-name error misclassified as a "file too large" error (#403)
- Restore: base64-decode `B`/`BS` (and nested `L`/`M`) attribute values before `TypeDeserializer` (crashed at sessions-metadata); cross-pool federated-user migration uses deterministic `migrated-<sub>` usernames + re-attaches restored IdPs to the BFF client; `boto3` `max_pool_connections` 10→32 for the 16-worker pool; S3 Vectors index included so restored knowledge bases retrieve hits (#422, #425, #423, #481)
- Build arm64 images on native ARM runners — `rag-ingestion` was built amd64 against an arm64 Lambda (`Runtime.InvalidEntrypoint`, uploads stuck with no embeddings) (#496)
- Restore stable IAM role names for AgentCore execution roles — auto-generated names force-replaced the create-only `executionRoleArn` into `UPDATE_ROLLBACK` (#495)
- Re-deploy artifact-render code when the live Lambda drifts from what we shipped (CDK bootstrap 503 stub was serving `artifacts.{domain}`) (#438)
- Restore the MCP-sandbox cert deploy var lost in the stack consolidation (NXDOMAIN → App `postMessage` origin mismatch) + synth-time guard (#434)
- Nightly/teardown reconciled with single-stack (delete `${prefix}-PlatformStack` via `delete-stack`; `always()` ephemeral auto-teardown so failed deploys never leak billable resources) (#499, #500)
- App-api granted `secretsmanager:PutSecretValue` (scoped to the auth-provider secret) so auth-provider config stops failing `AccessDenied`; Cognito `CreateGroup`/`AdminAddUserToGroup`/`AdminDeleteUser` for first-boot + rollback (#501, #494)
- Admin MCP tool discovery forwards the admin OIDC token (task role lacks `lambda:InvokeFunctionUrl`, so SigV4 discovery 403→502 for `AuthType=NONE` Lambda-URL servers) (#498)

### 🔒 Security

- New shared `apis.shared.security` package adopted app-wide: `url_validator.validate_external_url` (DNS-rebinding-safe SSRF guard rejecting loopback / link-local / RFC1918 / ULA / multicast / reserved / CGNAT + cloud-metadata), `ownership` helpers (404-not-403 to remove the enumeration oracle), and AWS-client error-mapping handlers (#443)
- `fetch_url_content` routed through the URL validator with manual redirect-chain validation (`follow_redirects=False`, ≤3 hops, each `Location` re-validated) (#f1cb0ae2)
- Outbound MCP SigV4 signing scoped to recognized AWS endpoints only — unrecognized hosts are refused instead of receiving task IAM credentials (#8819aefe)
- Static AST policy gates user-supplied diagram/analysis code sent to Code Interpreter to a plotting/data-analysis allowlist (bans subprocess/os/sys/socket/eval/exec/dunder) (#0e043730)
- Session-metadata `PUT` rejects (404) when the session id is owned by another user, closing a create-on-not-found enumeration oracle (#a4784556)
- User-supplied system prompts wrapped in a `PLATFORM_SAFETY_FLOOR` inside non-escapable `<user_instructions>` tags (#b089d564)
- Profile-sync hardening: persisted email and roles bound exclusively to the validated session/JWT (`current_user.*`), no longer influenced by the request body (#12defcfc, #458)
- Role-mapping validation (`jwt_role_mappings` regex `^[A-Za-z0-9_-]{2,64}$`, map-everyone tokens banned on `system_admin`) + a monotonic roles-version cache-invalidation counter (#cf613b15)
- Admin error-path sanitization (no env-var-name or input echo on errors); viewer-facing CloudFront + ALB pinned to a TLS 1.2+ minimum baseline; dedicated SSRF and cursor-validation test suites added (#7cb9047c, #484)

### ⚡ Performance

- Re-enabled Strands Bedrock auto prompt caching (`CacheConfig(strategy="auto")`), now safe after the upstream cachePoint/document-attachment collision was resolved in strands-agents 1.39.0 (#471)

### 🏗️ Infrastructure

- `PlatformStack` composes ~39 single-responsibility constructs under `infrastructure/lib/constructs/`; built in two phases (constructor + `wireCompute()`), eliminating every cross-stack `Fn::ImportValue` and deploy-ordering dependency (#396)
- Platform-as-bootstrap: CDK ships byte-stable placeholder assets from `infrastructure/bootstrap-assets/{app-api,inference-api,rag-ingestion,artifact-render}/`; real code ships via `aws ecs register-task-definition`+`update-service`, `aws bedrock-agentcore-control update-agent-runtime`, and `aws lambda update-function-code` (#396)
- Content-hash Docker build pipeline under `scripts/build/` (ECR-tag hit ⇒ skip rebuild) (#396)
- Shared CloudFront wildcard cert — new top-level `CDK_CLOUDFRONT_CERTIFICATE_ARN`; frontend / artifacts / mcp-sandbox fall back to it (section-specific wins); one `us-east-1` `{domain}` + `*.{domain}` cert with cert-missing guards (#491)
- AgentCore runtime execution role granted `bedrock:CountTokens` (context-attribution foundation) (#428)
- `/{prefix}/gateway/id` SSM publication + app-api Gateway-target IAM grants (`bedrock-agentcore:{Create,Get,Update,Delete,List}GatewayTarget` scoped to `gateway/*`) (#452)
- New `system-prompts` DynamoDB table (Conversation Modes; app-api CRUD, inference-api `GetItem` only) (#411)
- Restored ~22 SSM parameters (17 table, 4 bucket, `/inference-api/memory-id`) that the stack consolidation dropped and the restore tooling needs (#421)

### 📦 Dependencies

- Backend: `cryptography` 47.0.0 → 48.0.1, `starlette` 1.0.0 → 1.3.1, `python-multipart` 0.0.27 → 0.0.31, `pyjwt[crypto]` 2.12.1 → 2.13.0, `urllib3` pinned 2.7.0, `aiohttp` 3.13.5 → 3.14.1, `authlib` 1.7.0 → 1.7.1, `idna` pinned 3.15; new `beautifulsoup4` 4.13.5, `trafilatura` 2.0.0 (web-sources) (#487, #488, #378)
- Frontend: `@angular/*` 21.2.11 → 21.2.17, `@angular/cdk` 21.2.9 → 21.2.14, `@angular/build`/`cli` 21.2.9 → 21.2.16, `mermaid` 11.14.0 → 11.15.0; overrides `hono` ≥4.12.25, `undici` ≥7.28.0, `vite` ≥8.0.16, `piscina` ≥5.2.0, `@babel/core` bounded 7.29.7 (#487, #488)
- Infra: `aws-cdk-lib` 2.251.0 → 2.260.0, `aws-cdk` CLI 2.1120.0 → 2.1128.0 (#492)
- Remediates all 22 HIGH Dependabot findings plus easy MEDIUM/LOW (same set merged across #487, #488, #489)

### 🔧 CI/CD

- Deploy workflows (`platform.yml`, `backend.yml`, `frontend-deploy.yml`) gated to `workflow_dispatch`-only for the v1.0.0 release — `push:` triggers commented out so syncing/forking the codebase never auto-deploys into a user's AWS account; re-enable by uncommenting
- New `platform.yml` (CDK), `backend.yml` (build → API deploy), and `frontend-deploy.yml` workflows; `nightly-deploy-pipeline` rewritten platform → backend → frontend; legacy per-stack workflows/scripts/tests deleted (#396)
- New `ci.yml` pull-request test gate (backend pytest / frontend vitest / infra jest) on PRs into `develop`/`main`; deploys never run on PRs (#490)
- New `docs-deploy.yml` builds the Starlight site and publishes to GitHub Pages (#432)
- `aws-cdk` CLI pinned 2.1128.0 + Node 22 pinned in deploy jobs (#492); `Backend Stack` workflow renamed to `Backend Deploy` (#423); stale `6.` prefix dropped from the Seed Bootstrap Data workflow
- `CDK_ARTIFACTS_EXTRA_FRAME_ANCESTORS` plumbed through platform/nightly deploy workflows (#485)

### 📚 Docs

- New `.github/docs/deploy/upgrade-from-multi-stack.md` (legacy SSM cleanup, teardown); `ACTIONS-REFERENCE.md` config table reflects the single `PlatformStack`; deploy guides document `CDK_MCP_SANDBOX_CERTIFICATE_ARN`; corrected a stale SSM comment on mcp-sandbox origin wiring; devcontainer docker-GID gotcha documented in `dev-environment.md` (#396, #436, #437, #502, #391)

## [1.0.0-beta.27] - 2026-05-20

The largest release since the BFF cutover. Two new user-facing surfaces (Artifacts and MCP Apps host-renderer) each backed by a new CDK stack, an admin shell redesign that replaces the 15-card grid with a persistent grouped sidebar, recoverable `max_tokens` truncation with a Continue affordance, model-aware adaptive thinking for Opus 4.7, an inference-API `/ping` reaper fix, and a pre-migration backup tool. `bedrock-agentcore` 1.6.4 → 1.9.1, `boto3` 1.42.96 → 1.43.9, `strands-agents` 1.39.0 → 1.40.0.

### 🚀 Added

- **Artifacts feature** — agent-authored versioned standalone documents (HTML, Markdown, code) that render in a sandboxed iframe in a docked side panel. Backed by a new `ArtifactsStack` (DDB `user-artifacts` heads + version log with session GSI; private S3 `artifacts-content` bucket; render Lambda; CloudFront on `artifacts.{domain}`) and short-lived HMAC-signed render-token JWTs minted by app-api. Two new built-in tools (`create_artifact`, `update_artifact`) registered as default public tools so the feature works on first deploy. Versions are immutable (no `s3:DeleteObject` on inference-api). HTML mode allows scripts from `cdn.tailwindcss.com`, `esm.sh`, `cdn.jsdelivr.net`, `unpkg.com`; `connect-src 'none'`. Markdown mode wraps GFM input in a self-contained HTML render harness server-side. Frontend: docked resizable panel, auto-open on first creation, skeleton loader, latest-version on update, per-version history cards, preview/code toggle with syntax-highlighted source view, download button (#306, #309, #310, #311, #312, #314, #316, #317, #318, #319, #321, #322, #323, #324, #325, #326, #334)
- **MCP Apps host-renderer** — third-party MCP servers can ship UI alongside their tools. New `McpSandboxStack` (CloudFront on `mcp-sandbox.{domain}` with a CloudFront Function emitting per-resource `frame-ancestors` CSP; outer mount-page S3 bucket). Agent advertises `experimental.ui` on MCP `initialize`, fetches `ui_resource` payloads via `resources/read`, emits a `ui_resource` SSE event with `uri`, `permissions`, and `sandboxOrigin`. Frontend `<mcp-app-frame>` Angular custom element renders Apps in a sandboxed iframe with a `postMessage` bridge that enforces allowed message types (`ui/message`, `ui/update-model-context`) and origin checks. App-initiated `tools/call` proxied through app-api over an event broker. Explicit user consent prompt on first frame, persisted across reloads via card store. Default-on this release (`Defaults.MCP_APPS_HOST_ENABLED` flips false → true) with `AGENTCORE_MCP_APPS_SANDBOX_ORIGIN` wired into inference-api runtime env from SSM. Tools whose only output is a `ui_resource` are filtered out for non-capable clients. Committed `budget-allocator-server` example; runbooks updated (#296, #339, #342, #343, #344, #345, #346, #347, #348, #349, #352, #353, #355, #360)
- **Admin shell redesign** — persistent grouped sidebar nav (Usage & Spend / AI Configuration / Identity & Access / Customization) replaces the 15-card admin grid. `/admin` redirects to `/admin/costs`. Quotas (Tiers / Assignments / Overrides / Inspector / Events) collapses 5 sibling routes into a single tabbed page; Fine-Tuning (Access / Costs) collapses into one. "Back to Admin" link removed from 10 sub-pages. Cost summary cards restructured (title on its own row, icon as top-right corner accent) so "Cache Savings" / "Avg Cost/User" stop wrapping (#300)
- **Compact model browse + manage views** — manage-models and the Bedrock/Gemini/OpenAI browse pages redesigned as one-line scannable rows with expand-on-demand detail; slim inline filter toolbar; inline enable/disable toggle so status changes don't require opening the form; `rounded-2xl` matches the chat input (#332)
- **Compact tool catalog + form** — same redesign applied to admin tools list and create/edit form. Compact expandable rows; form flattened to shared list-page token set (`rounded-2xl`, `text-sm/6`, `text-2xl/8` header, `focus:ring-2`); no behavior changes (#335)
- **Admin-managed user-menu links** — new admin domain so org admins can curate the SPA user-menu links without code changes. Each link is either an external URL (new tab) or an in-app modal with admin-authored Markdown. New `user-menu-links` DDB table; admin CRUD at `/admin/user-menu-links` (`require_admin`); public enabled-only read at `/user-menu-links` (cookie-aware `get_current_user_from_session`) (#298)
- **Recoverable `max_tokens` truncation** — `MaxTokensReachedException` is classified specifically in the stream processor and emits a `max_tokens`-coded recoverable `stream_error` event. Continue is a resume, not a new turn: `continue_truncated` re-enters the agent loop with an empty-list prompt (assistant-prefill) bypassing quota / RAG / file-resolution. `lastTurnContinuable` marker on session metadata flows through `SessionMetadataResponse` so Continue reappears after a refresh. Frontend renders a compact inline "Response length limit reached" notice + Continue button (no verbose error bubble); continuation-aware message-map sync pins the partial and appends the continuation. `stream_error` is now an always-allowed parser event (#328)
- **Model-aware adaptive thinking + `effort` knob** — `_shape_thinking_value` is now model-aware. Opus 4.6/4.7, Sonnet 4.6, and Mythos emit `{type: "adaptive", display: "summarized"}` (the explicit `display` keeps the reasoning trace visible — Opus 4.7 defaults `display` to `"omitted"`); older models keep `{type: "enabled", budget_tokens: N}`. New `effort` canonical inference param wired through `additional_request_fields.output_config.effort` (NOT `additionalModelRequestFields`). Wired through the admin model form and the user-facing chat settings panel as a new select control with server-side allowed-set gating. Generic `allowed` enum on `ModelParamSpec` so the per-model effort-tier difference (Sonnet 4.6 vs Opus 4.7) is data, not a model-family branch (#331)
- **Pre-migration backup tool** — `scripts/backup-data/` produces a complete restore-friendly snapshot for a given `CDK_PROJECT_PREFIX`: all ~20 application DDB tables via `ExportTableToPointInTime`, user-content S3 buckets via `aws s3 sync`, full Cognito user pool config including identity providers and app clients with plaintext client secrets preserved, users / groups / group memberships, and best-effort AgentCore Memory events. Each run lands in a freshly-created versioned SSE-encrypted TLS-only `{prefix}-backup-{utc_timestamp}` bucket. `manifest.json` is the single source of truth for restore. Cognito password hashes are not exportable by AWS — documented prominently. Ephemeral session/state tables excluded by default. `workflow_dispatch` GitHub workflow wired via the existing OIDC composite action (#361)
- **Live tool output streamed into the tool rail** during artifact authoring (#316)
- **Markdown content-type support** in the artifact tool (#318)
- **Configurable extra CSP `frame-ancestors`** for the artifact origin (#314)
- **`<mcp-app-frame>` custom element + `postMessage` bridge** with origin- and type-enforcement (#346)
- **Tool result renderer registry** — signal-backed `ToolRendererRegistryService` keyed by tool name replaces the implicit text/JSON/image switch baked into `ToolUseComponent`. The default renderer reproduces the prior markup verbatim — zero visible change. `calculator`, `fetch_url_content`, and `create_visualization` migrated as proof points. Foundation for the MCP Apps `<mcp-app-frame>` renderer (#339)
- **Copy-to-clipboard button on chat code blocks** + Prism syntax-highlighting bundles for JavaScript, TypeScript, Python, and SQL alongside the existing C#/CSS bundles (#299)
- **Autofocus chat input on session load and switch** so the user can type immediately without clicking. Assistant-preview empty state opts out via a new `autoFocus` input (#333)
- **Denser session sidebar with skeleton + entry animation** — rows tighten from ~40px to ~32px (`py-2 → py-1.5`, `text-sm/6 → text-sm/5`); nested flex wrappers around the title removed; group gaps tightened. A 10-session list is ~25% shorter overall. Inactive items `font-normal`; active row `!font-medium` via `routerLinkActive` (#301)

### ✨ Improved

- **Spinners across admin / settings / fine-tuning / auth pages** — 24 loading spinners had been rendering as a uniform gray ring in dark mode (no visible motion); they now spin with the proper accent (#300)
- **Admin shell wider with sidebar label wrapping fixed** (#305)
- **User-menu links / in-app modals visually distinguished** in both modal preview and runtime rendering (#303)
- **`mcp-sandbox` outer CSP + inner mount aligned** with the upstream `ext-apps` basic-host reference; blob iframe rendering, first-class block element, Angular 21-specific fixes (#352, #353)
- **Dynamic per-resource CSP** for the sandbox proxy — CloudFront Function decodes a URL-encoded `?csp=` query param scoped to one resource and emits the per-request `Content-Security-Policy` header. Source loaded from `assets/mcp-sandbox/csp-function.js` with `frame-ancestors` JSON-injected at synth; substitution asserts the placeholder is present exactly once so a future refactor that loses it fails loudly at synth (#355)

### 🐛 Fixed

- **Critical:** `MaxTokensReachedException` surfaced as a generic leaky error (`...unrecoverable state... https://strandsagents.com/...`) and the only "recovery" re-sent the original prompt as a new user turn, so the model re-answered from scratch and re-truncated — an infinite loop. Continue is now a true resume (`continue_truncated` empty-list prompt, assistant-prefill on restored history) bypassing quota / RAG / file-resolution like the existing interrupt-resume path (#328)
- **Opus 4.7 400 on `thinking.type="enabled"`** — Opus 4.7 rejects the legacy thinking shape; model-aware `_shape_thinking_value` now emits `{type: "adaptive"}` for Opus 4.6/4.7, Sonnet 4.6, Mythos. Without this fix, Opus 4.7 turns failed at the SDK boundary (#331)
- **Float-typed `max_tokens` / `top_k` crashed boto3's Bedrock Converse client.** Untyped inference params (`Dict[str, Any]` from JSON) let a float reach the SDK, which rejects a float `maxTokens` with a hard validation error. Coerced to `int` at the single provider-translation chokepoint (covers fresh + resumed turns, all providers). The thinking-vs-`max_tokens` consistency guard previously used `isinstance(..., int)` and silently no-opped on float input; it now coerces first so an inconsistent request (`thinking >= max_tokens`) is rejected before reaching Anthropic. Model-ceiling cap protects against admin-configured `max_tokens` exceeding the model's hard limit (#329, #330)
- **Silent mid-stream microVM reaping on long generations.** AgentCore's idle reaper requires an integer `time_of_last_update` field alongside `status`; when absent, the platform reaps the microVM at `idleRuntimeSessionTimeout` regardless of reported status (`bedrock-agentcore-sdk-python#471`). Inference-api's `/ping` now emits a fresh timestamp on every call as the documented mitigation. Status casing also corrected to match `PingStatus`. Workaround until async-task busy tracking lands and we can report `HealthyBusy` (#338)
- **Frontend deploy bundles shipped the `'dev'` placeholder.** `scripts/stack-frontend/build.sh` invoked `ng build` directly, bypassing the npm `prebuild` lifecycle hook that runs `gen-version.js`. The user menu rendered "local" on `develop` and `main`. Build script now runs `gen-version.js` explicitly before the build (#336)
- **Chart.js artifacts loaded via `cdn.jsdelivr.net` rendered blank.** The artifact-origin CSP only permitted scripts from `cdn.tailwindcss.com` and `esm.sh`. Widened script-src to `cdn.jsdelivr.net` and `unpkg.com`, kept byte-identical across the render Lambda `CSP_SCRIPT_SRC` env var and the system-prompt allowlist (#326)
- **Admin user-menu-links resource fired a duplicate load request for non-admin users** — gated to admin-only (#315)
- **Artifact card z-index escapes its message row on focus** — scoped with `isolation: isolate` (#323)
- **`mcp-sandbox` CFN `Comment` overflowed AWS's 128-char cap** — twice, on the original RHP and the rebuild (#356, #357)
- **`mcp-sandbox` CSP not URL-decoded in CloudFront Function** — decoded properly; `x-csp-debug` diagnostic header added during the investigation (#358) and removed once the fix landed (#359)
- **Inner App iframe gained `allow-same-origin`** to match the upstream basic-host reference (#360)
- **Docker build hard-fail from rotated `curl` apt pin.** Debian rotated `curl 8.14.1-2+deb13u2` out of the trixie apt index (superseded by `+deb13u3`); the exact pin made every App API / Inference API Docker build on `develop` fail with `E: Version '8.14.1-2+deb13u2' for 'curl' was not found`. Pin bumped (#327)
- **Artifact env vars not passed to non-`ArtifactsStack` consumer workflows.** `validateConfig` runs on every stack synth (the `bin/` instantiates all enabled stacks), so consumer workflows need to pass `CDK_HOSTED_ZONE_DOMAIN`, `CDK_ARTIFACTS_ENABLED`, and `CDK_ARTIFACTS_CERTIFICATE_ARN` even though they don't synth `ArtifactsStack` directly. Five deploys failed on the develop merge before this fix (#307)
- **`infrastructure-stack` tests asserted a stale DDB count.** `resourceCountIs(18)` went red when `user-menu-links` landed (19 tables). Replaced the magic number with an enumerated, justified table list (#350)

### 🔒 Security

- **Artifacts isolation.** `artifacts.{domain}` is a different cookie-jar host from the SPA. CSP `connect-src 'none'` — artifacts cannot make outbound network calls. Render-token JWTs are scoped to one `(artifact_id, version)` and are HMAC-signed with a Secrets-Manager-managed key. S3 versions are immutable: there's no `s3:DeleteObject` grant on the inference-api role
- **MCP Apps isolation.** `mcp-sandbox.{domain}` is a separate origin from the SPA. Per-resource `frame-ancestors` CSP is emitted by a CloudFront Function on viewer-response. Inner App iframe carries `allow-same-origin` to match the basic-host reference. Explicit user consent (with reload persistence) gates first-time framing
- **Dead Bearer-only auth removed from app-api (#297).** A sweep of `app_api/` for `Depends(get_current_user)`, `Depends(security)`, `Depends(verify_token)`, and manual `Authorization` header reads turned up exactly two routes still on Bearer auth, both in `chat/routes.py`. Dead Bearer paths removed; `POST /chat/agent-stream` is documented as intentionally Bearer for non-SPA callers (API-key tooling, scripts). All other app-api routes are cookie-based BFF auth post-beta.24

### ⚠️ Breaking changes

- **MCP Apps default-on.** `Defaults.MCP_APPS_HOST_ENABLED` flips false → true. To remain opt-in, set `AGENTCORE_MCP_APPS_HOST_ENABLED=false` in inference-api task env. If MCP Apps is enabled but `mcp-sandbox` isn't deployed, `ui_resource` events emit with empty `sandboxOrigin` and the SPA cannot frame the App (#349)
- **App-api Bearer-only auth removed (#297).** External integrations calling `apis/app_api/` routes with `Authorization: Bearer` must switch to the API-key feature (`auth/api_keys/`, `X-API-Key`) before deploying beta.27. `POST /chat/agent-stream` remains Bearer-acceptable for non-SPA callers

### 🏗️ Infrastructure

- **New `ArtifactsStack`** (gated by `config.artifacts.enabled`) — DDB `user-artifacts` table, private S3 `artifacts-content` bucket, render Lambda, CloudFront on `artifacts.{domain}`, Route53 alias. Consumes `/artifacts/render-token-key-arn` SSM (published by `InfrastructureStack`); publishes `/artifacts/bucket-name`, `/artifacts/bucket-arn`, `/artifacts/table-name`, `/artifacts/table-arn`, `/artifacts/origin`. Requires `CDK_HOSTED_ZONE_DOMAIN`, `CDK_ARTIFACTS_CERTIFICATE_ARN` (must be in `us-east-1`)
- **New `McpSandboxStack`** (gated by `config.mcpSandbox.enabled`) — S3 mount-page bucket, CloudFront on `mcp-sandbox.{domain}` with a CloudFront Function for dynamic per-resource CSP, Route53 alias. Publishes `/mcp-sandbox/origin` SSM, consumed by inference-api at runtime as `AGENTCORE_MCP_APPS_SANDBOX_ORIGIN`. ACM cert must be in `us-east-1`
- **New `UserMenuLinksTable`** in `InfrastructureStack` + `/admin/user-menu-links-table-name` and `/admin/user-menu-links-table-arn` SSM parameters (#298)
- **New `ArtifactRenderTokenSecret`** in `InfrastructureStack` (Secrets Manager, AWS-managed encryption, `generateSecretString` 64-char) gated on `config.artifacts.enabled`. SSM `/artifacts/render-token-key-arn` publishes the ARN. Lives in `InfrastructureStack` (not `ArtifactsStack`) so app-api can read it without taking a stack-deploy-order dependency on `ArtifactsStack`
- **Inference-api conditionally consumes `mcp-sandbox` SSM** when `config.mcpSandbox.enabled` is true. Mirrors the artifacts conditional-SSM pattern; two synth tests cover present/absent (#349)

### 🔧 CI/CD

- **Backup workflow** wired as `workflow_dispatch` against the existing OIDC composite action (#361)
- **All five consumer workflows** now thread `CDK_HOSTED_ZONE_DOMAIN`, `CDK_ARTIFACTS_ENABLED`, `CDK_ARTIFACTS_CERTIFICATE_ARN` so synth-time validation doesn't fail on workflows that don't synth `ArtifactsStack` directly (#307)
- **Frontend build** runs `gen-version.js` explicitly before `ng build` so deployed bundles bake the real version (#336)
- **`infrastructure/test/infrastructure-stack.test.ts`** enumerates the 19 DDB tables instead of asserting `resourceCountIs(18)` (#350)
- **Docker `curl` pin** bumped to `8.14.1-2+deb13u3`; pin policy documented as "follow Debian point-releases" (#327)

### 📦 Dependency upgrades

- `bedrock-agentcore` 1.6.4 → 1.9.1 (with coupled `boto3` 1.42.96 → 1.43.9, `botocore` / `s3transfer` following). CHANGELOG audited end-to-end: no breaking changes for our memory/identity usage. Validated with a read-only dev smoke test (memory `get_memory_strategies` / `retrieve_memories` + identity `list_workload_identities`) and the full backend suite. Test-infra side effect: `botocore` 1.43 newly reads `Credentials.account_id` during endpoint construction; on a `RefreshableCredentials` (SSO) object that forces a refresh → `GetRoleCredentials`, which `moto` does not implement. Combined with `backend/src/.env`'s `AWS_PROFILE` leaking via `load_dotenv(override=True)`, this red-ed the suite order-dependently. Added per-test autouse scrub fixtures for `AWS_PROFILE` and the `DYNAMODB_*` / `COGNITO_*` config families, mirroring the existing `_clear_skip_auth_env` fixture for the same `.env`-bleed bug class (#337)
- `strands-agents` 1.39.0 → 1.40.0. Gated on a token-count audit and a compaction double-fire check. `use_native_token_count` default flipped true → false (Strands PR #2284) is inert for our token accounting — the flag gates only `BedrockModel.count_tokens()`, which Strands calls solely from `_estimate_input_tokens()` to populate `projected_input_tokens` on `BeforeModelCallEvent`. Our cost-badge / context-% / compaction-trigger plumbing reads from `inputTokens` + `cacheReadInputTokens` + `cacheWriteInputTokens` directly, so the flip is transparent (#340)

### 🧪 Test Coverage

- Backend + frontend regression coverage for `MaxTokensReachedException` classification, the `continue_truncated` resume path, `stream_error` always-allowed parser gating, and the `lastTurnContinuable` refresh-survival marker round-trip (#328)
- Backend regression coverage for adaptive thinking shape per model marker, `effort` allowed-set gating, and the float→int coercion path on `max_tokens` / `top_k` (#329, #330, #331)
- `infrastructure/test/mcp-sandbox-stack.test.ts` (264 lines) — synth + CFN unit coverage including the placeholder-substitution invariants (#343, #355)
- `infrastructure/test/mcp-sandbox-csp-function.test.ts` (357 lines) — `frame-ancestors` quote-escaping, including `'none'` (which would otherwise produce `''none''`, a JS syntax error) (#355)
- `infrastructure/test/inference-api-stack.test.ts` — two synth cases gating `AGENTCORE_MCP_APPS_SANDBOX_ORIGIN` wiring on `config.mcpSandbox.enabled` (#349)
- `infrastructure/test/cors.test.ts` (53 lines) — new CORS test surface
- `infrastructure/test/infrastructure-stack.test.ts` — 19 DDB tables enumerated with one-line justifications instead of count assertion (#350)
- Frontend specs: `mcp-app-bridge`, `mcp-app-card-state.service`, `mcp-app-consent.service`, `mcp-app-message.service`, `mcp-app-proxy.service`, `mcp-app-state.service`, `proxy-url`, `artifact-http.service`, `artifact-state.service`, `artifact-source.component`

### 📚 Docs

- `docs/kaizen/scoping/mcp-apps-host-renderer.md` — initial scoping document for the MCP Apps Host Renderer initiative (#296)
- `step-04-deploy.md` — "Register an MCP-Apps-capable MCP server" section with `budget-allocator-server` example + committed `ToolCreateRequest` payload (no auto-seed; registration stays an explicit per-env opt-in) (#349)
- `step-05-verify.md` — manual e2e dogfood scenario exercising all six Definition-of-Done MCP Apps interactions (#349)
- `docs/artifacts/...` — corrected cert-reuse guidance for subdomain primaries (#308)
- `CLAUDE.md` — `ui_resource` SSE row + deploy-order line updated for the live flag and conditional `mcp-sandbox` SSM consumption (#349)
- `.env.example` — documents `BFF_COOKIE_DATA_KEY_SECRET_ARN` (carry-over from beta.25) (#276)
- Architecture rules surfaced for Copilot CLI: 3-package import boundary, inference-api Runtime 404 trap, deploy order, SSE error model. Points to `.kiro/steering` and `.claude/skills` for deeper dives (#361)
- Forward-looking A2A guard: if exposing an A2A server, `AgentCard.capabilities` must include `streaming=True` or clients hang ~40 min (`sample-strands-agent-with-agentcore` commit `50c9112`) (#338)
- Kaizen-2026-05-15 hygiene — replaced dead source URLs in `kaizen-research` (the `bedrock/whats-new/` 404, the `docs.claude.com` claude-code release-notes 301→404, and the inactive `anthropics/courses`); fixed `aws/amazon-bedrock-agentcore-{sdk-python,starter-toolkit}` repo-slug typos to the correct `aws/bedrock-agentcore-*` slugs (#338, #341, #302, #304)

## [1.0.0-beta.26] - 2026-05-13

Small focused release. Multi-sheet XLSX support for the spreadsheet analysis tool, async refactor of the spreadsheet file-lookup path, user default model preference applied at chat time, nightly E2E pipeline restored, and upstream contribution governance (PRs restricted to collaborators, Dependabot version-update PRs disabled).

### 🚀 Added

- Multi-sheet XLSX support in the `analyze_spreadsheet` tool. Each sheet converts to its own deterministic CSV (`stem.sheetname.csv`) with a primary alias (`stem.csv`) for the first sheet. Defensive caps via env vars `MAX_SHEETS_TO_CONVERT` and `MAX_ROWS_PER_SHEET` prevent latency blowout and context-window exhaustion on pathological workbooks. Skipped/truncated sheets are surfaced to the model with markdown footers documenting per-sheet conversion status
- `_sanitize_sheet_name()` produces filesystem-safe deterministic CSV filenames; `_parse_sheet_inventory()` extracts structured sheet metadata from bootstrap stdout without `eval`-style evaluation; `_safe_int()` for defensive integer parsing; `_format_sheet_note()` for the per-call markdown footer

### ✨ Improved

- `analyze_spreadsheet`, `list_spreadsheets`, `_find_file`, `_get_kb_files`, and `_get_session_files` are now `async def`. Every DynamoDB call is offloaded via `asyncio.to_thread` so the event loop keeps scheduling other coroutines for the full round-trip duration
- `inference_api/chat/routes.py::_build_tabular_inventory` is now `async` and awaits the file-operation calls directly, replacing the nested `asyncio.run` + thread pool executor pattern that could deadlock under concurrent chat load. Closes the regression introduced in #260
- `analyze_tool` code generation stashes the filename as a `_FNAME` variable inside the generated snippet to prevent f-string interpolation conflicts when filenames contain quotes or special characters (`repr()` indirection in `_build_preview_code`)
- `_clean_stderr` now respects the `MAX_ERROR_CHARS` budget strictly, accounting for ellipsis length

### 🐛 Fixed

- User-saved default model preference (`defaultModelId` in user settings) is now applied at chat time when the request doesn't specify a `model_id`. Previously the persisted preference was silently ignored and chat fell back to the hardcoded factory default. RBAC is re-checked on the resolved default to prevent access to permissions that have since been revoked. A missing user-settings table now surfaces as `503` instead of silently dropping the user choice. Fixes #161
- Nightly E2E pipeline failures from cookie/JWT validation against the dynamic CloudFront URL, missing CDK certificate ARN in the nightly job, agent test timeouts on multi-tool turns, and cross-region Bedrock model routing flakes (switched the suite from global to US-region model IDs) (#290)

### 📚 Docs

- `backend/src/.env.example` — BFF cookie encryption documentation updated to reflect the beta.25 shift from direct KMS cookie encryption to Secrets Manager-mediated approach. Documents the new `BFF_COOKIE_DATA_KEY_SECRET_ARN` variable, the SHA-256 cross-task derivation, and the SSM parameter path with example ARN format

### 🔧 CI/CD

- Nightly E2E pipeline restored after multi-attempt fix (#290): CloudFront URL handling, CDK certificate ARN wiring, agent test timeout bumps, US-region Bedrock model IDs, rebase on develop to pick up #248

### 🛡️ Governance

- **CONTRIBUTING.md** documents that pull requests are restricted to approved collaborators (GitHub "Collaborators only" setting). Issues remain open to everyone; maintainers triage and either implement upstream or coordinate next steps with the reporter. Adds collaborator checklist (link tracking issue, single logical change per PR, DCO sign-off, green CI, respect backend import boundaries enforced by `backend/tests/architecture/test_import_boundaries.py`) (#293)
- **`.github/dependabot.yml`** — `open-pull-requests-limit: 0` across all four ecosystems (pip, frontend npm, infrastructure npm, github-actions). Disables scheduled version-update PRs; security updates are unaffected and will still be raised when a CVE is published. Existing groups, labels, schedules retained for easy reversal (#293)

### 🧪 Test Coverage

- `backend/tests/agents/builtin_tools/spreadsheet_analysis/` — 2,800+ lines of new tests across 8 files. Notable: `test_analyze_tool_integration.py` (779 lines, multi-sheet XLSX + CSV workflows end-to-end), `test_sheet_inventory.py` (307 lines, parser robustness against malformed bootstrap output), `test_clean_stderr.py` (202 lines, strict error-char budget), `test_build_preview_code.py` (127 lines, filename escaping), plus `test_helpers.py`, `test_find_file.py`, `test_list_spreadsheets.py`, `test_strip_first_row.py`
- `frontend/ai.client/src/app/session/services/model/model.service.spec.ts` (56 lines) — default-model resolution flow
- `frontend/ai.client/src/app/settings/pages/chat-preferences/chat-preferences-settings.page.spec.ts` (101 lines) — Chat Preferences settings UI

## [1.0.0-beta.25] - 2026-05-11

Production-readiness fix for the BFF Token Handler shipped in beta.24. Fixes three production-breaking bugs introduced by beta.24: event-loop-blocking sync boto3 on every cookie-bearing request, per-process AES-256 keys that can't round-trip cookies across ECS tasks, and an in-process-only refresh lock that races Cognito rotation across replicas. Also ships PDF thumbnails, rich attachment previews, spreadsheet analysis tools, centralized 401 handling, and a `SKIP_AUTH` local-dev bypass.

### 🐛 Fixed

- **Critical (beta.24 regression):** `SessionRefreshMiddleware` ran sync boto3 (DynamoDB + Cognito) on the uvicorn event loop so Angular's ~8-endpoint page-load fan-out produced ~16 serialized blocking AWS calls per user per minute. Observable as ALB 504s, 15.6s p-max `TargetResponseTime` at 0.7% CPU, `/files/quota` outliers reaching ~80s. Every boto3 call in `SessionRepository` and `CognitoRefreshClient.refresh` now offloads via `asyncio.to_thread`; `_resolve_session` is wrapped in a per-session `asyncio.Future` single-flight so N concurrent same-session callers share one loader invocation; `_maybe_slide` dispatches `touch_last_seen` as a detached `asyncio.Task` (with strong reference on the middleware to prevent GC); `_DEFAULT_SLIDING_RENEWAL_THROTTLE_SECONDS` raised 60s → 300s to de-align from the 60s refresh-leeway window (#264)
- **Critical (beta.24 regression):** `CookieCodec` called `kms:GenerateDataKey` on first use per process, so each app-api task minted its own random AES-256 key. Once `desiredCount` went above 1, cookies sealed on Task A failed as `bad seal` on Task B (~50% of requests). Data key is now generated once via Secrets Manager `generateSecretString` (44-char, ~261 bits entropy) encrypted at rest with the existing `BFFCookieSigningKey` CMK; `CookieCodec._ensure_cipher` reads the secret and derives the AES-256 key via SHA-256; `kms:GenerateDataKey` dropped from the runtime task role (#273, #274)
- **Critical (beta.24 regression):** In-process `single_flight` and `get_session_lock` only coalesce same-session callers within one Python process. Under multi-replica, two tasks could each call `cognito-idp:initiate_auth` with the same refresh token; Cognito rotates on the winner and the loser silently logs the user out. New DDB conditional-write lock (`try_acquire_refresh_lock` / `release_refresh_lock` on `BFFSessionsTable`, reusing the existing `dynamodb:UpdateItem` grant) elects exactly one leader fleet-wide; followers poll the row and adopt the leader's tokens. `update_tokens` gains strict-owner condition (`refresh_lock_owner = :owner`) that atomically `REMOVE`s the lock attrs on successful persist and rejects stale-leader stomps via `ConditionalCheckFailedException`. Absolute-lifetime guard added ahead of lock acquisition so we don't burn a Cognito refresh on a row that's about to TTL-evict (#273, #275)
- Per-message cost double-count on tool-use turns — Strands' `AgentResultEvent` cumulative `accumulated_usage` overwrote the last assistant message's per-call usage via `.update()`. Route the result-extracted cumulative on the `metadata_summary` turn-summary track instead of `metadata` (#270)
- Context-% inflation within a tool turn — Bedrock reports each per-LLM-call `inputTokens` as the full context sent on that call, so Strands' summed `accumulated_usage` over-reports. `stream_coordinator` no longer accumulates `metadata_summary` into `accumulated_metadata`; per-call `metadata` last-write-wins so the value equals the most recent call's full input = current context. Summed across `inputTokens` + `cacheReadInputTokens` + `cacheWriteInputTokens` since `AgentResult.context_size` under-reports by 99%+ under prompt caching (#270)
- `LatencyMetrics.time_to_first_token` changed from `int` (placeholder 0) to `Optional[int]` (placeholder `null`) — a real TTFT can't be 0ms and aggregations need to distinguish absence from a real value (#270)
- Session-expired mid-session left users stranded with a generic toast or no feedback on SSE. Every 401 now flows through `SessionService.handleUnauthorized()`, which dedupes concurrent calls and navigates once with preserved `returnUrl` (#277)
- Session loss not surfaced until the next HTTP call failed. Added cookie-presence fast-path (JS-readable `__Host-bff_csrf` cookie absence implies `__Host-bff_session` also gone) and visibility re-probe on tab refocus (#277)
- Login & first-boot lava-lamp backdrop dark-mode CSS never applied on cold load — `html.dark .X` selectors don't match under Angular's emulated view encapsulation, and `ThemeService` was never injected in the pre-auth tree. Switched to `:host-context(html.dark) .X` and forced `ThemeService` construction via `provideAppInitializer` (#271)
- XLSX→CSV filename mismatches in the Code Interpreter sandbox triggered retry loops. Targeted error hints, tolerant filename matching for CSV↔XLSX aliasing, schema footer preservation on errors

### 🚀 Added

- Server-rendered PDF page-1 thumbnails on attachment cards. New `ThumbnailRenderer` MIME-dispatcher (PDF today via `pypdfium2`, lazy-cached `_thumb.png` sibling in S3, render runs in `loop.run_in_executor`); new `GET /files/{upload_id}/thumbnail` returning a short-lived presigned URL; single-file + session-cascade deletes clean up thumbnails. Frontend: `FileUploadService.getThumbnail()` returns a typed `ready` / `unsupported` / `unavailable` result; PDF badge renders `object-cover` (#263)
- Rich previews in user messages — iMessage-style image mosaic (1-bubble / 2-col / 1+2 split / 2×2 / 5+ with `+N` overlay) with full-screen lightbox + arrow-key navigation; document-style cards for non-images with tinted header + folded corner + content excerpt. New `GET /files/{upload_id}/preview-url` and `GET /files/{upload_id}/text-snippet` (first 2KB UTF-8) (#254)
- Inline markdown preview for `.md` files in attachment cards; full-screen modal viewer via `ngx-markdown` instead of opening raw source in a new tab (#262)
- Spreadsheet analysis tools — `list_spreadsheets` enumerates CSV/XLSX across KB + attachments (with size + MIME metadata); `analyze_spreadsheet` runs Python analysis in Code Interpreter with schema detection (skiprows probing), cleaned pandas/numpy tracebacks, and 10K/600-char output/error truncation. Injected per-request via `extra_tools` (#f88ce7ec, #0ab90bb1)
- `SKIP_AUTH=true` local-dev bypass in `apis.shared.auth.dependencies` returns a fake admin user from all three auth dependencies. Optional tuning: `SKIP_AUTH_ROLES`, `SKIP_AUTH_USER_ID`, `SKIP_AUTH_EMAIL`. Startup guard in `app_api/main.lifespan` refuses to boot when `SKIP_AUTH=true` is paired with any non-localhost entry in `CORS_ORIGINS`. Inference-api intentionally not bypassed (all SPA traffic flows through app-api) (#272)
- New CI workflow `.github/workflows/skip-auth-guard.yml` greps CDK source, workflow files, and Dockerfiles for `SKIP_AUTH=true` / `SKIP_AUTH: true` patterns and fails the build if any leak into deployed config. SHA-pinned `actions/checkout`, `ubuntu-24.04` (#272)
- `SessionRepository.try_acquire_refresh_lock(session_id, owner, lock_ttl_seconds)` and `release_refresh_lock(session_id, owner)` for cross-task refresh coalescing (#273, #275)
- `apis/shared/sessions_bff/single_flight.py` — new `resolve_once(session_id, loader_coro_factory)` primitive for in-process coalescing of the session-resolve path (#264)
- CAUTION comment in `stream_coordinator` documenting that `AgentResult.context_size` / `EventLoopMetrics.latest_context_size` return only `inputTokens`, under-reporting by 99%+ under prompt caching (#270)

### ✨ Improved

- File metadata utilities (`backend/src/apis/shared/files/models.py`) for consistent attachment handling — `FileMetadata`, `FileContent`, size formatting, MIME-type inference — shared between routes and the chat-input component
- Spreadsheet-analysis system prompt clarifies filename vs. sandbox-path handling; tool docstrings expanded with critical guidance on retries
- Stream processor error handling for Code Interpreter responses is more defensive
- Updated `test_session_refresh_preservation.py`'s `InstrumentedTable` to differentiate lock-acquire / token-persist / slide writes so `update_item_side_effect` injection only fires on the persist path (preserving original test intent) (#273)

### 🔒 Security

- `kms:GenerateDataKey` and `kms:DescribeKey` dropped from the app-api runtime task role (least privilege). Only `kms:Decrypt` remains, invoked by Secrets Manager on the caller's behalf when reading the CMK-encrypted `BFFCookieDataKeySecret` (#274)
- `SKIP_AUTH=true` gated by boot-time CORS-origin allowlist + CI guard workflow; fails closed for any deploy target we haven't anticipated instead of blocklisting known cloud env vars (#272)

### ⚡ Performance

- `SessionRefreshMiddleware` resolve path now coalesces Angular's ~8-endpoint page-load fan-out to 1 `get_item` and 0 `update_item` on the critical path (previously ~16 serialized blocking AWS calls per user per minute). Response latency independent of `touch_last_seen` DDB latency after the `_maybe_slide` fire-and-forget refactor (#264)
- `CookieCodec` initialization dropped from `kms:GenerateDataKey` + per-cold-start round trip to a one-shot Secrets Manager `GetSecretValue` + local SHA-256. No more per-task cold-start KMS call (#274)
- Thumbnail render runs in `loop.run_in_executor` so the request worker isn't blocked; lazy `_thumb.png` sibling in S3 means steady-state thumbnails are a HEAD + presign, not a render (#263)

### 🏗️ Infrastructure

- New `BFFCookieDataKeySecret` (Secrets Manager, encrypted with `BFFCookieSigningKey` CMK); SSM parameter `/${projectPrefix}/auth/bff-cookie-data-key-secret-arn` publishes the ARN
- App-api task role: added `secretsmanager:GetSecretValue` on the new secret; removed `kms:GenerateDataKey` and `kms:DescribeKey` on `BFFCookieSigningKey`; kept `kms:Decrypt`
- `appApi.desiredCount` raised 1 → 2 — concurrency slack so a single blocked event loop can no longer halt all ingress

### 📦 Dependencies

- Backend: `strands-agents` 1.37.0 → 1.39.0, `strands-agents-tools` 0.5.1 → 0.5.2, new: `pypdfium2` (#265, #263)

### 🧪 Test Coverage

- `tests/apis/shared/middleware/test_session_refresh_bug_condition.py` (12 cases) — encodes the seven sub-conditions of the event-loop-blocking bug as Hypothesis properties. Fails on unfixed code (by design); passes on fixed code (#264)
- `tests/apis/shared/middleware/test_session_refresh_preservation.py` (19 cases) — locks in 11 preservation invariants that must remain unchanged for non-buggy inputs (#264)
- `tests/apis/shared/sessions_bff/test_single_flight.py` (6 cases) — primitive-level coverage for the new `resolve_once` module (#264)
- `tests/apis/shared/sessions_bff/test_session_refresh_cross_task.py` (480 lines) — two-task integration coverage over moto DDB for the cross-task refresh lock, follower-polling/adoption, TTL recovery, headline invariant that two tasks racing in parallel call Cognito at most once (#273)
- 8 new repository tests for the lock primitive (acquire on unlocked row, contention blocks peer, TTL recovery, distinct-session isolation, release-by-owner-only, atomic clear on token persist, condition fails when peer owns the lock, phantom-row-prevention on acquire, strict-owner release condition, absolute-lifetime guard ahead of refresh) (#273, #275)
- `tests/agents/main_agent/streaming/test_per_message_cost_attribution.py` — three regression cases for the `metadata` vs `metadata_summary` contract; two parametrized cases for `stream_coordinator` current-context semantics including all-three-buckets-summed under cache-read/write (#270)
- `tests/costs/test_calculator.py` — 26 cases of direct coverage for `CostCalculator` (per-bucket pricing, cache scenarios against Sonnet 4.5 rates, defensive missing-key / None handling, `calculate_cache_savings`, `validate_*` predicates) (#270)
- `tests/auth/test_skip_auth.py` — `SKIP_AUTH` dependency-bypass + env-override coverage, startup guard allowlist behavior, skip-auth-guard.yml regex matches (#272)
- Session-wide autouse fixture in `tests/conftest.py` scrubs `SKIP_AUTH_*` env so developer `.env` bleed doesn't silently turn on the bypass in test runs (#272)
- Infrastructure-stack tests: dropped bootstrap-custom-resource assertions; added negative lock that no `AwsCustomResource` emits `kms:GenerateDataKey` / `secretsmanager:PutSecretValue`; positive assertion on `generateSecretString` shape (44-char, no punctuation, no space); fixed two pre-existing stale resource-count assertions (16→18 DDB tables, 3→6 secrets) (#273, #274)

## [1.0.0-beta.24] - 2026-05-06

### 🚀 Added

- BFF Token Handler: cookie-based auth replacing `localStorage` Bearer tokens. Opaque session id in a `__Host-bff_session` httpOnly cookie sealed with AES-GCM under a KMS-wrapped data key; Cognito tokens stored server-side in `BFFSessionsTable`; confidential `CognitoBFFAppClient` (secret in Secrets Manager) for server-side code exchange; `SessionRefreshMiddleware` silently refreshes Cognito tokens; `CSRFMiddleware` enforces double-submit tokens on unsafe methods
- BFF auth routes on app-api: `GET /auth/login` (Cognito PKCE, optional `identity_provider` + `return_to`), `GET /auth/callback`, `GET /auth/session`, `POST /auth/logout` (returns `{post_logout_url}` so the SPA bounces through Cognito Hosted UI to clear the upstream session)
- Cookie-authenticated `POST /chat/stream` SSE proxy to inference-api `/invocations`; owns the `httpx.AsyncClient` lifecycle so headers flush immediately; forwards `OAuth2CallbackUrl` for tool-side OAuth consent scoping; `_build_upstream_url()` percent-encodes the AgentCore Runtime ARN as a single path segment and appends `?qualifier=DEFAULT`
- CloudFront `/api/*` behavior with a viewer-request prefix-strip function; SPA fallback scoped to S3 via a separate viewer-request function so API errors pass through unchanged
- Sliding session lifetime: cookie `Max-Age` and DDB row TTL bump on every successful resolution, capped at `BFF_SESSION_ABSOLUTE_LIFETIME_SECONDS` (default 30 d) and throttled by `BFF_SESSION_SLIDING_RENEWAL_THROTTLE_SECONDS`
- Voice mode WebSocket-ticket proxy on app-api: `POST /voice/ticket` + WebSocket `/voice/stream` with HMAC ticket codec, DynamoDB replay store, and per-text-frame `auth_token` / `user_id` injection on the upstream relay (#211, #233)
- Per-conversation cost + context-window badge above the composer, backed by write-time aggregation on the session row; color-graded SVG ring with tooltip showing underlying token counts including cache reads and writes (#223)
- Context compaction SSE event surfaced inline as an "Earlier messages summarized" indicator with cumulative turn count; rehydrates after refresh via `totalSummarizedTurns` on the session-metadata GET (#243)
- Per-model inference parameters with canonical-name translation to provider-native shapes; Anthropic extended thinking via `supportedParams.thinking` with budget validation and temperature/top_p/top_k suppression (#203)
- Settings → Advanced panel for per-request inference-param overrides, persisted in sessionStorage
- Frosted-glass login card with primary-color blob backdrop; respects `prefers-reduced-motion` (#246)
- `GET /admin/auth-providers/cognito-redirect-uri` for admin-only Cognito domain lookup (replaces the retired `/config.json` fetch)
- XLSX-specific RAG chunker with header-row heuristics that skip title/banner rows; multi-sheet name prefix preserves context across embeddings
- Batched S3 Vectors writes (50 vectors per batch) to prevent request-body-size failures on large embedding batches
- AST-based architectural boundary tests enforcing `inference_api`, `agents/`, `apis.shared`, and `app_api` import rules (#200)
- New infrastructure: `BFFSessionsTable`, `BFFCookieSigningKey` (KMS), `CognitoBFFAppClient` + secret, `VoiceTicketReplayTable`, `VoiceTicketSigningSecret`
- `CognitoConfig.supportedIdentityProviders` (env `CDK_COGNITO_SUPPORTED_IDPS`) so the BFF client can federate beyond COGNITO
- `.env.example` now documents Cognito and BFF Token Handler env vars (previously zero coverage)

### ✨ Improved

- BFF refresh-token rotation hardened: rotation writes retry up to three times with 50/100 ms backoff and fail closed if every attempt fails; no-rotation responses take a single best-effort write
- `CookieCodec` promoted to a process-wide singleton so the `/auth/callback` seal and `SessionRefreshMiddleware` unseal use the same KMS-derived key
- SSE proxies (`/chat/stream` and `/chat/api-converse`) now own the upstream `httpx.AsyncClient` lifecycle and close it in the generator's `finally` block so headers flush immediately (#217)
- BFF callback seeds the Users row directly from ID-token claims (`email`, `name`, `picture`, `custom:roles` / `cognito:groups`); fixes first-login users missing email and falling back to Cognito provider-group roles
- Anonymous-user 401 lands on SPA `/auth/login` (with `returnUrl`) instead of Cognito Hosted UI; 401 toasts suppressed while the redirect is in flight (#228)
- `LoginPage` now redirects authenticated users to `returnUrl` instead of requiring a manual Sign In click (#226)
- Migrated `APP_INITIALIZER` to Angular 19+ `provideAppInitializer`; bootstrap's 401 path now hangs the promise so the SPA can't render during the queued redirect (#226)
- Angular build defaults to production via `defaultConfiguration`; `ng serve` defaults to development
- `scripts/gen-version.js` prebuild hook reads the monorepo root `VERSION` file and emits `src/version.ts` so the bundle carries the committed version
- Cost-badge pricing sums per-message metadata (matching the persisted C# records) and includes `cacheReadInputTokens` + `cacheWriteInputTokens` in context-window occupancy
- Compaction state lazy-loads on the AgentCoreMemory existing-session path; prevents default-zero writes overwriting persisted counters on refresh
- `ChatStateService` seeds cost / context signals from session metadata on route change; clears stale state before new metadata loads
- Legacy sessions lazy-backfill `totalCost` and `lastContextTokens` on first read — no migration script required
- `ToolAccessService` catalog now sources from DynamoDB via `freshness.get_all_tool_ids`; admin create/update/delete invalidate the snapshot
- Google's `initiate_consent` path always sends `prompt=consent` so Disconnect/Reconnect actually re-issues a refresh token (#245)
- In-process token cache gained a TTL (default 3000 s) so AgentCore Identity's refresh flow gets a chance to run before the upstream 3600 s lifetime (#210)

### ⚠️ Changed

- **Breaking:** SPA-facing routes no longer accept `Authorization: Bearer`. Cookie auth is required. External callers must migrate to the BFF session flow or hit `/chat/agent-stream` (Bearer-only) instead
- **Breaking:** `POST /chat/stream` is now the cookie-authenticated BFF proxy. The legacy in-process agent loop moved to `POST /chat/agent-stream` for API-key and scripted callers
- **Breaking:** SPA `/auth/callback` route removed. The BFF callback at `${appApiUrl}/auth/callback` is the only OAuth landing
- **Breaking:** SSM parameters `/auth/cognito/app-client-id` and `/oauth/callback-url` deleted. Consumers must migrate to `/auth/cognito/bff-app-client-id` and register a per-system callback URL
- Public PKCE Cognito client decommissioned; `InferenceApiStack`'s runtime authorizer and `AppApiStack`'s `COGNITO_APP_CLIENT_ID` repoint to the BFF client
- `/config.json` runtime fetch retired; `appApiUrl`, `version`, and `cognitoDomainUrl` resolved via build-time injection + a dedicated admin endpoint
- `ConfigService` collapses to a thin signal accessor over `environment.appApiUrl`; `inferenceApiUrl`, `cognitoAppClientId`, `cognitoRegion`, and `environment` fields removed from `RuntimeConfig`
- `apis.app_api.costs`, `apis.app_api.tools.models`, `apis.app_api.storage`, and `apis.app_api.auth.api_keys` moved to `apis.shared.*`. Out-of-tree imports must update (#200)
- `lastTemperature` on `SessionPreferences` and `isReasoningModel` on `ManagedModel` removed; Pydantic v2 `extra="ignore"` handles legacy rows (#203)
- CloudFront origin `readTimeout` capped at the 60 s default max (was 180 s, which failed `InvalidRequest` on distribution update)
- CodeQL and Dependabot workflows retargeted from `develop` to `main` (#247)

### 🐛 Fixed

- CloudFront distribution-wide `errorResponses` rewrote `/api/*` 4xx into 200 + `index.html`; Angular `HttpClient` choked parsing HTML as JSON (#230)
- BFF chat proxy was calling the AgentCore Runtime data plane with the ARN unencoded and no `qualifier`; 404 on every `POST /chat/stream` (#231)
- `CDK_CERTIFICATE_ARN` missing from frontend synth/deploy jobs caused the `/api/*` origin to fall back to `HTTP_ONLY`, breaking same-origin `__Host-` cookie assumptions (#229)
- Frontend CI was building with `development` config on `develop`-branch cloud deploys, bundling `localhost:8000` into the deployed app; Private Network Access blocked loopback calls (#224)
- Trailing commas in `CDK_COGNITO_CALLBACK_URLS` / `CDK_COGNITO_LOGOUT_URLS` produced empty strings Cognito rejected with a regex validation error (#222)
- OAuth-paused agent orphaned after resume because the agent cache keyed on the unbuilt prompt but the snapshot persisted the built one; resume landed on a different slot, the paused agent got cache-hit on the next non-resume turn, Strands raised "must resume from interrupt" (#207)
- Cost summary writer raised `decimal.InvalidOperation` when `MessageMetadata.cost` was a breakdown dict instead of a float; rollup silently went stale (#208)
- `reasoningContent` blocks dropped by session persistence broke subsequent Bedrock calls on thinking + tool use turns (required thinking signature field missing) (#203)
- `ensure_session_metadata_exists` GSI gating (#194) regression test: `preview-chat` spec race where mock pollution in the shared vitest worker pool failed with cryptic "undefined" error instead of a clear assertion
- `preview-chat` test flake from module-level `vi.mock('@microsoft/fetch-event-source')` resolved to a different `vi.fn()` instance under the shared worker pool; replaced with a `FETCH_EVENT_SOURCE` `InjectionToken`
- `cost.service.spec` absorbed stray `resource()` loader request by switching to `httpMock.match(...)` (#225)
- Agentcore-identity tests were failing when local `.env` defined `AGENTCORE_RUNTIME_WORKLOAD_NAME`; autouse fixture now scrubs it (#214)
- Session cost/context signals previously preserved stale values across session changes; seed + reset on route change fixes it (#223)
- Compaction state wrote default zeros on first sub-threshold turn of an existing AgentCoreMemory session; lazy-load on `update_after_turn` fixes the silent undercounting (#243)
- `_merge_inference_params` ungated request-side passthrough could let users submit future canonical keys the admin hadn't bounded; now gated against `KNOWN_CANONICAL_PARAMS` (#203)
- Voice WS config-frame injection was a one-shot flag; a SPA sending any non-config text frame first could consume the slot and let subsequent config frames forge identity. Injection now runs on every text-type frame and overwrites `user_id` (#233)
- Cross-origin `HttpClient` requests to app-api now carry the BFF cookie via a new `withCredentialsInterceptor`; previously 160+ calls 401'd after a successful cross-origin login (#221)
- `/auth/callback` same-origin `return_to` splice grafts the scheme + netloc from `BFF_POST_LOGIN_REDIRECT_URL` onto the path so cross-origin dev (`:8000` → `:4200`) lands on the SPA origin (#221)

### 🔒 Security

- BFF `return_to` control-byte bypass closed — `_sanitized_return_to` rejects all C0 control bytes (U+0000..U+001F), not just CR/LF, defeating browser URL-parser strip tricks like `/\t/evil.com` (#221)
- AES-GCM cookie codec now binds the cookie version byte into associated data and stops swallowing KMS infrastructure errors as decode failures (transient KMS hiccups no longer log every active user out) (#213)
- BFF session-cookie tokens validated against `COGNITO_BFF_APP_CLIENT_ID` by a separate validator instance; the SPA validator's client_id check would have rejected every BFF-issued token (#213)
- Pygments 2.19.2 → 2.20.0 (ReDoS in GUID-matching regex, Dependabot alert #71) (#247)
- CodeQL remediation: log-injection on user-controlled `model_id` and other inputs, unused imports/locals across infrastructure, explanatory comments on empty-except blocks (#247)
- Markdown-rendered links remain `rel="noopener noreferrer"` (carried from beta.23)
- Dependabot security alerts resolved: pillow 12.2.0, cryptography 47.0.0, python-multipart 0.0.27, aiohttp 3.13.5, uuid 14.0.0 (#199)

### 📦 Dependencies

- Backend: `pillow` 12.2.0, `cryptography` 47.0.0, `python-multipart` 0.0.27, `aiohttp` 3.13.5, `pygments` 2.19.2 → 2.20.0
- Frontend Angular: `@angular/*` 21.2.7 → 21.2.11, `@angular/cdk` 21.2.5 → 21.2.9, `@angular/build` / `@angular/cli` 21.2.6 → 21.2.9
- Frontend minor/patch group: `tailwindcss` 4.2.2 → 4.2.4, `vitest` 4.1.2 → 4.1.5, `ngx-markdown` 21.1.0 → 21.2.0, `@ng-icons/*` 33.2.0 → 33.2.2, `postcss` 8.5.8 → 8.5.12, `jsdom` 29.0.1 → 29.1.0, `fast-check` 4.6.0 → 4.7.0, `uuid` 13.0.0 → 14.0.0
- Frontend dev: `@analogjs/vite-plugin-angular` 3.0.0-alpha.26 → 3.0.0-alpha.53, `@analogjs/vitest-angular` 3.0.0-alpha.26 → 3.0.0-alpha.30
- Frontend transitive overrides: `vite >= 7.3.2`, `dompurify >= 3.4.0`, `lodash-es >= 4.18.0`, `hono >= 4.12.14`, `@hono/node-server >= 1.19.13`, `undici < 8.0.0` (jsdom compatibility), mermaid's nested `uuid` pinned to 14.0.0
- Infrastructure: `aws-cdk-lib` 2.248.0 → 2.251.0, `aws-cdk` 2.1117.0 → 2.1120.0, `@types/node` 25.5.2 → 25.6.0

### 🏗️ Infrastructure

- New resources: `BFFSessionsTable`, `BFFCookieSigningKey` (KMS), `CognitoBFFAppClient` + secret in Secrets Manager, `VoiceTicketReplayTable`, `VoiceTicketSigningSecret`
- CloudFront `/api/*` behavior on the frontend distribution with viewer-request prefix-strip function; SPA fallback moved from distribution-wide `errorResponses` to a viewer-request function on the S3 behavior
- CloudFront origin `readTimeout` capped at 60 s (CloudFront default max without a service-quota increase)
- Public PKCE Cognito client decommissioned; SSM parameters `/auth/cognito/app-client-id` and `/oauth/callback-url` removed
- `InferenceApiStack` runtime authorizer repointed to `/auth/cognito/bff-app-client-id`
- `AppApiStack` `COGNITO_APP_CLIENT_ID` env repointed to the BFF client; new env vars: `BFF_AUTH_CALLBACK_URL`, `BFF_POST_LOGIN_REDIRECT_URL`, `BFF_SESSION_ABSOLUTE_LIFETIME_SECONDS`, `BFF_SESSION_SLIDING_RENEWAL_THROTTLE_SECONDS`, `VOICE_TICKET_*`, `INFERENCE_API_URL`
- IAM grants on app-api: Secrets Manager read for BFF client secret + voice ticket signing secret, KMS `GenerateDataKey`/`Decrypt` on the cookie signing key, DynamoDB CRUD on sessions and voice ticket replay tables
- `FrontendStack`: `/config.json` `BucketDeployment` and invalidation removed; `runtimeConfig` object gone; `/auth/cognito/domain-url` SSM lookup removed

### 🔧 CI/CD

- CodeQL and Dependabot workflows retarget from `develop` to `main` (#247)
- Frontend cloud builds pinned to `BUILD_CONFIG=production` (#224)
- `CDK_CERTIFICATE_ARN` added to frontend synth/deploy jobs (#229)
- `CDK_AWS_ACCOUNT` surfaced as E2E variable
- Seed script integrated into E2E workflow for bootstrap data provisioning
- RAG-ingestion workflow path filters include `backend/src/apis/shared/embeddings/**`

### 🧪 Test Coverage

- BFF session handler: codec round-trip + tamper rejection, CSRF validation, repository CRUD with TTL, multi-tab refresh-token-storm coalescing (asserts N concurrent requests for the same session drive exactly one Cognito refresh exchange)
- BFF chat SSE proxy: auth gate, header/body/URL relay, SSE and non-SSE paths, upstream 4xx/5xx propagation, `ConnectError` → 502, `TimeoutException` → 504, CSRF missing/mismatch/valid, TTFB < 200 ms integration test backed by a real uvicorn server with a slow upstream
- Voice ticket: 30 backend + 2 frontend tests (codec, replay, service, URL builder, config-frame injection on every text frame, route auth gates)
- New `tests/apis/inference_api/test_chat_service.py` covering the paused-agent cache-eviction fix (#207)
- `tests/architecture/test_import_boundaries.py` AST-based boundary enforcement (#200)
