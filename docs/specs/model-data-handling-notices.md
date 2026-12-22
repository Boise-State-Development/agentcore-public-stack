# Model data-handling notices

Status: built (Fable 5.2 curation PR, #2083). Covered models stay off in prod until governance answers issue #1845.

## 1. Why

Most catalog models are **standard**: Bedrock keeps no prompts or responses. A few are AWS **covered models**:

- Every Fable 5.x card requires the account's Bedrock data-retention mode to be `aws_review`.
- Mythos 5.1 and 5.2 require `aws_review` or `provider_data_share`.
- Opus 5.6 is the first Opus on the list (Anthropic's Covered Models list and Bedrock data retention page, read 2026-12-22). Opus 5.5 and Sonnet 5.6 are not on it.

In those modes Bedrock keeps all of the model's traffic for up to 30 days for automated abuse detection, and AWS staff may read traffic its classifiers flag (Bedrock user guide, "Abuse detection", and each card's "Data Retention" section, read 2026-11-16). Under any other mode every request fails with a 400 before inference.

That is a different privacy promise from the rest of the catalog. For a university the concrete worry is FERPA: faculty and staff pasting student records into a model whose traffic AWS keeps and may have people read. Whether the institution's AWS agreement covers that is a question for counsel. The platform's part is to make sure nobody reaches such a model without being told, and that enabling one is a recorded, deliberate admin act.

## 2. The marking

`apis/shared/models/data_handling.py`.

- A catalog row has `dataHandling`, `standard` or `provider_review`, and an optional `dataHandlingNotice` (at most 1,000 chars).
- **The floor.** A row whose id names Fable or Mythos 5+, or Opus 5.6+, is `provider_review` whatever the write asked for. The read applies the same floor (`effectiveDataHandling`), so a row written before the field existed is still marked.
  - A later release in any of the three lines is assumed covered until its card says otherwise. Wrongly showing the notice costs a click; wrongly hiding it costs the disclosure.
  - An admin can mark any other model `provider_review`, but cannot unmark a covered one.
- The API returns `dataHandlingNoticeText` (the row's notice, else `DEFAULT_PROVIDER_REVIEW_NOTICE`) and `dataHandlingNoticeDigest` (16 hex chars of SHA-256 over that text).
- The default wording is generic on purpose, because other organizations deploy this stack. Governance owns the final text (#1845). An admin can set it per row, and a reworded notice gets a new digest, so every user is asked again.

## 3. Admins

- The catalog card and the Manage Models list show a "Kept for review" badge. A curated covered model is added **disabled**.
- **Enabling needs an acknowledgement.** A write that puts users in reach of a `provider_review` model needs `acknowledgeDataHandling: true`; without it the API answers 409 (`ENABLE_ACKNOWLEDGEMENT_REQUIRED`). That covers creating one enabled, enabling one, and marking an enabled one. The form's dialog quotes the notice users will see, so the dialog can't be skipped by calling the API directly.
- **Audited.** Each such write records `managed_model.provider_review_enabled` (target `managed_model`), with the digest of the notice the admin approved in `after`.
- **Never chosen for users.** A `provider_review` model can't be the catalog default, and no model can name one as its retirement successor (400). Both would put users on it without them choosing it. The form's successor list leaves such models out.
- **The real gate is still RBAC.** Grant the model only to roles governance approves.

## 4. Users

### 4.1 Where the notice is asked

- **The chat model picker** shows the badge and a second line, "Its provider keeps conversations for review." The first time a user chooses the model, a dialog shows the notice: "Use <model>" or "Keep my current model". **Settings → Chat Preferences** asks the same when the model becomes the user's default (`ModelDataNoticeService.confirmBeforeChoosing`).
- **Anywhere else, the server asks** (§5). The SPA shows a **Review notice** button under the refusal. Confirming stores the confirmation and sends the last message again (`ModelDataNoticeService.confirmRequired`, `SessionPage.onModelNoticeReviewRequested`).

### 4.2 The confirmation

- `GET /users/me/settings/model-notices` → `{acknowledgements: {<modelId>: {acknowledgedAt, noticeDigest}}}`.
- `POST /users/me/settings/model-notices {modelId}` records one. The **server** stamps the time and the digest of the notice the catalog holds now, so a client can't record a wording it never showed. A model with no notice to confirm is a 404.
- **Stored on its own item**, `USER#<id>` / `MODEL_NOTICES` on the user-settings table (`apis/shared/model_notices/repository.py`), as a map capped at 50 entries (oldest confirmation dropped). It is never a field on `SETTINGS`: that item is read before every first token, and every settings save rewrites it (CLAUDE.md, small invariants). The first cut of this feature put it there; it moved before merge.
- A confirmation matches only at the current digest. A reworded notice asks again, in the picker and on the server.

## 5. The server gate

`apis/shared/model_notices/gate.py`: `unconfirmed_model_notice(user_id, row)`.

The picker can only ask users who open it. Every path below reaches the model without it, so the server checks on all of them:

| Path | Where it's checked | What the user gets |
|---|---|---|
| Chat turn (web, terminal, iOS), including an `@`-mention | `/invocations`, `_model_notice_refusal`, before the session lease | `stream_error` `model_notice_required` (below) |
| Agent bound to the model | same; the Agent's binding wins, as in `_resolve_turn_model` | same; the text says "This conversation runs on …" |
| Shared Project harness | same (a harness is an Agent turn) | same |
| Saved default whose notice was reworded | same; the default is read only when neither the request nor an Agent names a model | same |
| Scheduled run, watcher run, standing-thread post | same: each is a headless `/invocations` turn as its owner | the run's turn is refused; the owner confirms in the app and the next run goes through |
| API key: `/chat/api-converse`, `/v1/messages`, `/v1/chat/completions`, `/v1/responses`, `count_tokens` | `api_key_guard.check_model_access`, step 6b | 409, kind `model_notice_required` (`retry: false` on `/v1`) |

**The refusal.** It's a `stream_error` with `code: "model_notice_required"`, `recoverable: true` and `metadata: {error_kind, model_id, model_name, notice_text, notice_digest}`. Its message quotes the notice and says how to confirm. Like the model-access refusal it is **not persisted**: nothing ran, and the remedy is to confirm and send again.

- The SPA reads the metadata (`modelNoticeFrom`) and shows **Review notice** under the reply.
- The terminal and iOS clients render the message text. They need no change: the event shape is the existing `stream_error`.

**Not gated.**

- A resume or a `max_tokens` continuation. These finish a turn that already passed the gate.
- A handoff brief and a session prepare. These build only; a brief reads the source conversation on its own model.
- A local stack with no user-settings table, which could never store a confirmation. The picker still asks there.
- Side-channel calls (titles, tool summaries, compaction, extraction) run on their own task models. An admin can't route those to a `provider_review` model without seeing its badge.

**Cost.**

- **Turn path.** A standard model returns before any I/O. A plain chat turn judges the row `resolve_effective_model` already returned. An Agent or default turn reads the in-process catalog cache. Only a `provider_review` turn pays one `GetItem` on `MODEL_NOTICES` before the first token. Today that is no turn at all, because Fable is off everywhere. On a deployment that enables one, it's a few milliseconds on those turns only.
- **Prompt and cache.** Nothing reaches the system prompt, `toolConfig` or history.
- `test_turn_path_io_inventory.py` is unchanged.

**Failure.** If the confirmations can't be read, the turn is treated as unconfirmed and the notice is asked again. Fail closed, for the same reason as the floor.

## 6. Decisions and what's left

- **Agent Designer.** The model cards show no badge, and the Designer preview renders the refusal's text with no Review button. An author who binds a `provider_review` model confirms it in the chat picker. The invoker must already hold the model (the binding is access-checked per invoker), so it is always in their picker. A badge on the cards needs `dataHandling` on the bindable-model `meta`; left for when a covered model is first enabled.
- **API-key and terminal users** confirm in the web app; there's no dialog to show them. The 409's message says where to go.
- **No per-model opt-out for roles.** Whether a role may use a covered model at all is RBAC's job, not this notice's.
- **Measurements still owed on an opted-in account** (Fable curation PR): the cache minimum (card: 512), the forced-`tool_choice` 400, and the thinking binding.

## 7. Dev validation recipe (never calls a covered model)

1. In dev's Manage Models, edit a standard row the test user already has (e.g. Haiku 5.5). Set Data handling to "Kept for review" and save. The acknowledgement dialog appears, and the audit log gains `managed_model.provider_review_enabled`.
2. As the test user, delete `USER#<id>` / `MODEL_NOTICES` if it exists. Send a turn on that model **by its picker** and check the dialog, then the stored digest.
3. Bind the same model to a private test Agent. Reword the row's notice so the stored digest goes stale. Send a turn to the Agent. Expect the `model_notice_required` refusal with **Review notice**; confirming resends, and the turn runs.
4. Put the row back to "Standard" with no notice, and delete the test Agent.

Dev opted in to `aws_review` on 2026-12-15, so Fable 5.2 and Opus 5.6 run there. In prod, covered-model rows stay disabled and the data-retention mode does not change (`PutAccountDataRetention`) until #1845 is answered.
