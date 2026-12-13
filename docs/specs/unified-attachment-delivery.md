# Unified attachment delivery: one planner, decided in tokens, measured by evals

**Status:** Proposed 2026-11-09. Phases 0–4 built and validated on dev (2026-11-10/11).
§11 Q3 resolved 2026-11-10 from the phase 0 readout: the document budget is half the
chat ceiling and the chat ceiling keeps counting documents (§5.2). Phase 5 (overflow,
§4.3.2) built 2026-11-10 and validated on dev 2026-11-11; the overflow readout
(`docs/testing/attachment-overflow-search-2026-11.md`) set its steering threshold above
every set measured, because steering to search did not save tokens at 2, 4 or 8 documents.
**Motivating gap:** users report that they cannot attach documents that are large
enough, or enough of them, to a conversation. The limits they hit (4 MB per file,
5 files per message, 7 MB per message) are mostly ours, not the model's, and they
are expressed in bytes while the thing that actually runs out is tokens.
**Related:** `docs/specs/large-document-attachments.md` (the by-reference class and
the attachments KB this generalises), `docs/specs/document-context-offload.md`
(digest, `document_read`, offload and rehydration), `docs/specs/drive-folder-attachments.md`
(the manifest pattern), `docs/specs/eval-harness.md` §9 and §15 (the harness the
measurement plan extends), `docs/specs/turn-path-ttft.md` (the budget every change
here is held to), `docs/specs/release-ledger.md` (where the cost and timing numbers
are read from).

File and line references are from `develop` at c802eb667 (2026-11-09).

---

## 1. Problem

### 1.1 The limits users hit, and what causes each

| Limit | Value | Where | Real cause |
|---|---|---|---|
| Per-file inline size | 4 MB | `INLINE_DOCUMENT_MAX_BYTES`, `apis/shared/files/models.py:165`; SPA `MAX_FILE_SIZE_BYTES` | Bedrock Converse's 4.5 MB document cap. AWS documents that it does not apply to PDFs on Claude 4 and later, and it never applies to text sent as text |
| Files per message | 5 | `MAX_FILES_PER_MESSAGE`, `models.py:258`; `_apply_message_file_cap`, `inference_api/chat/routes.py:1804` | Our choice. Converse's five-document cap covers only non-PDF document blocks, and `apis/shared/models/document_cap.py` already projects the overflow to text |
| Combined bytes per message | 7,000,000 | `INLINE_ATTACHMENTS_MAX_TOTAL_BYTES`, `models.py:235` | AgentCore Memory's 10 MB event quota. The persisted user message carries the raw bytes, base64-encoded |
| Per-conversation | none | — | Only the 1 GB per-user storage quota |

So one of the three is a provider constraint, and that one has narrowed since the
limit was set.

### 1.2 Seven delivery paths, selected in three places, by bytes

| Path | File types | Selected by |
|---|---|---|
| Native `document` block | pdf, docx, txt, md, html ≤ 4 MB | Not tabular, not pptx, not reference-class, inside the 7 MB budget |
| Text projection | Non-PDF documents on Converse | Sixth and later non-PDF document; or all of them with `CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` (on in our dev and prod, off by default) |
| Text extraction | Any document, text-only model | Catalog `inputModalities == ["TEXT"]`; 60,000 characters per turn |
| Read on demand | Documents 4–50 MB, folder files, over-budget documents | `is_reference_document`, `models.py:187`; digest or stub in the message, `document_read` for the content |
| Search | Prepared reference documents | `ATTACHMENT_KB_ENABLED`; never offered for over-budget references |
| Code Interpreter tools | csv, xls, xlsx, pptx | `is_tabular_file` / `is_presentation_file`; never inline |
| `image` block | png, jpeg, gif, webp | `content_type`; no downscale, no image-specific limit, dropped rather than referenced when over budget |

The rules live in the SPA (hard-coded mirrors; `file-upload.service.ts:199-205`
states that no endpoint serves them), in app-api admission (`max_size_for`,
`app_api/files/service.py:225`) and on the turn path (`_resolve_turn_attachments`,
`routes.py:2973`). Every selector reads bytes and MIME type. None reads a token
count, a page count or the model's context window.

### 1.3 Inconsistencies this produces today

- `.sql` is admitted as `text/plain` and then dropped inline: `DocumentHandler.SUPPORTED_EXTENSIONS`
  (`agents/main_agent/multimodal/document_handler.py:14`) does not list it. The
  filename still appears in the attached-files marker.
- Spreadsheets are capped at 4 MB on upload while `analyze_spreadsheet` accepts 25 MB.
- `handleApiError` maps any backend "too large" to `FileTooLargeError(0, MAX_FILE_SIZE_BYTES)`,
  so a rejected pptx or large document reads "File too large: 0 B. Maximum: 4 MB"
  (`file-upload.service.ts:990`).
- The composer's count check reads `pendingUploads()` only (`chat-input.component.ts:2877`),
  while `remainingFileSlots` (:710) also counts restored, imported and folder attachments.
- Two token estimators for a document: bytes/4 in `compaction_policy.py:160`,
  pages × 1,500 in `apis/shared/files/document_tokens.py:79`. The first under-counted
  a `document_read` slice by about 3× on dev on 2026-11-07 (22k estimated, ~62k real).
- Non-Bedrock providers get raw document and image blocks: `document_cap` and the
  text projection are installed only for `ModelProvider.BEDROCK` (`agent_factory.py:257`).
- The TUI's MIME map lacks `.sql` and it checks nothing client-side.

### 1.4 What a bigger context window does not fix

A 1M-token window does not make a large inline document free:

- **Cache re-writes.** The 2026-08-03 prod scan found attachment sessions were 11% of
  sessions and 31% of spend; 48% of that cohort's cost was cache writes, because the
  document enters the cacheable prefix and is re-written in full on every cold turn.
- **Compaction ceilings sit far below the window.** On dev, Haiku 5.5 is pinned at a
  50k ceiling and 70k hard ceiling; a 24-page PDF took one turn to 97.8k on 2026-11-07,
  and the document was cut two turns later.
- **Long-context pricing.** Haiku 5.5 costs more above 100,000 prompt tokens.

The budget for what goes in context is therefore a cost and quality decision per
model, not the window size (§5).

## 2. Reference behaviour: the Claude apps

Read from Anthropic's help centre and API documentation on 2026-11-09.

| | Claude apps | This stack today |
|---|---|---|
| Per file | 500 MB | 4 MB inline; 50 MB by reference; 25 MB pptx |
| Count | 20 files per chat; 20 images per message | 5 per message; no per-chat cap |
| PDF ≤ 100 pages | Text and visuals | Native block up to 4 MB, no page rule |
| PDF 101–1,000 pages | Text only | By reference if over 4 MB |
| PDF > 1,000 pages | Rejected | Accepted up to 50 MB |
| Other documents | Text extraction only; embedded images not read | Native block or text |
| xlsx | Requires code execution | Code Interpreter tools |
| Images | 8000×8000 px, 10 MB; downscaled to the model's maximum | 4 MB, sent as uploaded |
| Overflow | Projects switch to retrieval near the context window (no threshold published) | Only documents of 4–50 MB |

What to adopt is the **logic**: the governing unit is tokens in the context window,
the file count is generous, PDFs change mode by page count, and retrieval is the
overflow. What not to adopt yet is the 500 MB figure (§11, Q2).

### 2.1 Provider constraints that remain on Bedrock

| Constraint | Value | Status |
|---|---|---|
| Document and image sources for Claude | `bytes` only; no S3 location, no Files API | Documented by AWS and Anthropic |
| Non-PDF document blocks per request | 5, 4.5 MB each | Documented; avoided entirely by sending text |
| PDF pages per request | **100** on Haiku 4.5 (200k window); **600** on Haiku 5.5 and Sonnet 4.6 (1M window). Per PDF block: the refusal names the block, `A maximum of N PDF pages may be provided` | **Measured** on dev, 2026-11-09 |
| Request payload | **32 MB** on the wire (the base64 body), for all three: 31.8 MB accepted, 32.2 MB refused. The same whether one PDF or six. Anthropic's 20 MB does not apply on Bedrock | **Measured** on dev, 2026-11-09 |
| Image | 5 MB base64 on Bedrock; 8000×8000 px; stricter per-image limit above 20 image and PDF blocks | Documented by Anthropic |
| AgentCore Memory event | 10 MB | Ours to avoid (§6.2) |

**How the two ceilings were measured.** `backend/scripts/probe_bedrock_document_ceilings.py`
sends Converse requests on dev that differ only in the dimension under test, and
records each refusal verbatim. Pages: a PDF of N near-empty pages at 10, 100, 101,
600 and 601. Payload: one page whose bytes are an embedded noise image, at 19, 21,
31, 31.8, 32.2, 32.6 and 33 MB on the wire, sent both as one PDF and split into
PDFs under 4 MB.

- **Each PDF page image costs about 1,565 input tokens** on every model probed:
  15,650 for 10 near-empty pages and 936,051 for 600 on Sonnet 4.6, and 15,639 for
  10 on Haiku 5.5. So the 600-page ceiling is a context ceiling too: 600 pages leave
  about 64k tokens of a 1M window for everything else. On a 200k model, 100 pages
  already take 156k.
- **The page's text is billed on top, at the model's own tokenizer.** Measured on dev
  on 2026-11-10 with the 32-page `delivery_report_30k.pdf` fixture, whose row facts
  say `tokens.text` 30,779 (characters / 4):

  | Model | 10 empty pages | The 32-page PDF | Its text alone | Text ÷ `tokens.text` |
  |---|---|---|---|---|
  | Haiku 4.5, Sonnet 4.6 | 15,624 | 78,966 | 29,298 | **0.95** |
  | Haiku 5.5, Opus 4.7, Opus 5.5 | 15,639 | 92,896 | 43,225 | **1.40** |

  The PDF is the page images plus the text, to within 0.1%, on every model. A .docx
  costs its text (42,152 against 43,225 for the same prose sent as text). So the
  per-model difference is the tokenizer, not the page: a prose page is about 2.5k
  tokens on Sonnet 4.6 and 2.9k on Haiku 5.5. (The phase 0 readout's "~128k on
  Haiku 5.5" for the 85-page fixture was the pages × 1,500 estimate; its
  whole-document rows, about 2.9k a page, are the measurement.)
- **The payload refusal is misleading.** Over 32 MB, Bedrock answers `Input is too
  long for requested model`, the same text as a context overflow, although the
  request held about 1,600 tokens. Anything that maps that error to "too many
  tokens" will misreport a payload overflow.
- CountTokens refuses document input (`Document input not supported for token
  counting`), so a PDF's page-image cost cannot be measured before sending. The
  planner's estimate is per page plus the text at the model's factor (§5.2).

## 3. Goals and non-goals

**Goals**

1. One function decides how every attached file reaches the model, for every file type
   the platform accepts and every provider.
2. Limits a user can reason about: a file count and a per-file size, with everything
   else handled by the platform choosing a mode, never by rejecting the file.
3. Parity with the Claude apps on count and PDF rules.
4. Every delivery decision is recorded and measurable for speed, cost and answer quality,
   and no limit is raised without a measured readout.

**Non-goals**

- Audio and video.
- Files over 50 MB (§11, Q2).
- Changing Project files or assistant knowledge bases. They keep their own full-context
  and retrieval rules; the planner's fact model (§4.1) is designed so they could adopt
  it later.
- Enabling Bedrock citations.

## 4. Design

### 4.1 File facts, computed once at upload

Every file row gains a small, immutable fact set written by preparation:

| Fact | Meaning | Source |
|---|---|---|
| `class` | `document`, `tabular`, `presentation`, `image` | MIME and extension, one table in `apis/shared/files/` |
| `tokens.text` | Token count of the extracted text layer | Counted at prepare time |
| `tokens.native` | Estimated cost as a native block (PDF: text plus per-page image; image: the vision formula on the downscaled size) | Computed at prepare time |
| `pages` | PDF page count; `None` otherwise | Prepare |
| `hasTextLayer` | False for a scanned PDF | Prepare |
| `units` | `page`, `paragraph` or `line` | Existing sidecar field |

Today only documents over 4 MB are prepared (`_after_upload_ready`, `service.py:618`).
This spec prepares **every** document-class file, so the text layer, the digest and
the facts exist for all of them. A file whose facts are not ready when a turn arrives
falls back to today's byte rules for that turn; the turn never waits for preparation.

One estimator replaces the two in §1.3, and both compaction and offload read
`tokens.native` from the row.

### 4.2 The planner

A pure function in `apis/shared/files/attachment_plan.py`:

```
plan_attachments(files: list[FileFacts], model: ModelFacts, held: ConversationFacts) -> AttachmentPlan
```

- `ModelFacts`: context window, input modalities, provider, the in-context attachment
  budget (§5).
- `ConversationFacts`: attachment tokens already in context for this conversation.
- `AttachmentPlan`: one entry per file with `mode`, `tokens`, and a `reason` code.

It does no I/O. It reads rows the turn path has already resolved, so it adds no read
and no parse before the first token.

### 4.3 The ladder

Each file takes the first mode it qualifies for, in attachment order, against the
remaining budget.

| Mode | What the model receives | Qualifies when |
|---|---|---|
| `native` | PDF `document` block, or `image` block | PDF within the page limit and the budget, on a model with image input; any image |
| `text` | The extracted text, wrapped as `<document>` | Any non-PDF document within the budget; a PDF with a text layer that is over the visual page limit but within the budget; any document on a text-only model |
| `on_demand` | Digest plus `document_read` | Over the remaining budget, or facts not yet ready and over today's byte limits |
| `search` | Digest plus `document_read` with `query` | `on_demand` and indexed in the attachments KB; preferred by guidance once the conversation's on-demand set passes a size the eval sets (§4.3.2) |
| `tool` | An inventory line; content through the spreadsheet or deck tools | Tabular and presentation files |

Rules that hold across the ladder:

- A non-PDF document is never sent as a native block. Text is what the Claude apps
  send, it removes the 4.5 MB and five-document constraints, and it makes behaviour
  the same on every provider. This promotes the existing text projection from an
  option to the rule. The Converse projection asks `attachment_plan.documents_as_text()`,
  the active profile's rule, so the projection and the plan always agree.
- A Word table is rendered through `docx_markdown`, never `docx_paragraphs`, for any
  reader whose text a model reads. `docx_paragraphs` is a search index: it puts each
  cell in its own paragraph and drops blank cells, so a value loses its column.
  Measured on dev on 2026-11-06, Haiku 4.5 and Opus 5.5 both read values from the
  wrong column, giving wrong or no values for 13 of 18 table lookups, while a native
  block and `docx_markdown` text answered them equally (`document_cap.py` docstring).
  `CLAUDE.md` keeps this as a one-line rule.
- A PDF in `text` mode keeps `page_range` available, so a figure can still be read
  natively on demand.
- A scanned PDF over the visual page limit has no usable text layer and goes
  `on_demand`.
- Images are downscaled server-side at upload to the largest size any curated model
  uses, so no image is rejected for size and none exceeds 5 MB encoded.
- A file is never dropped. Today's "skipped" and "send it in a follow-up" outcomes
  become `on_demand`.

### 4.3.2 Overflow: indexing and the conversation's on-demand set (phase 5, built)

Phase 3 spends the budget per turn, so several turns can each attach a document the
model cannot hold, and the conversation fills with documents read on demand. Reading
one on demand is cheap. Finding a fact in one of eight, when the question does not say
which, means a `pattern` call per document. Phase 5 indexes those documents and
steers the model to search across them.

- **What is indexed.** Under the `token` profile, `attachment_plan.indexes_for_search`
  decides. It admits a document whose row facts say the planner would send it
  `on_demand` on its own on `SEARCH_INDEX_REFERENCE_MODEL`: the smallest document
  budget any curated model gets (Haiku 5.5's 25k) at the default 1.40 tokenizer
  factor and the 100-page limit. So a ~18k-token docx or a 10-page prose PDF
  qualifies, and a 3k-token memo does not. A reference-class document keeps its own
  rule: prepared, under either profile. The `legacy` profile indexes nothing new.
  `attachment_index.is_eligible` and `search_status` read the rule. So do the daily
  reconcile and the re-index on open, so turning the profile off removes these
  documents at their next sync.
- **When.** The prepare Lambda's facts run (`{"action": "facts"}`) writes the facts
  and then syncs the index entry in the same invocation. That run is the only one that
  can decide, because the facts are what decide. The Lambda reads
  `ATTACHMENT_PLAN_ENABLED` for this, set by CDK only while the flag is on. Ingest
  takes the 68–264 s the large-document spec measured, so a document sent in the
  turn that attaches it is not searchable yet. It goes `on_demand`, and nothing
  waits for the index.
- **`search` mode.** A file the ladder sends `on_demand` (over the budget, over the
  byte budget, reference-class, or pending facts) whose row the KB can already search
  is planned `search`. The reason code is the same as for `on_demand`, so
  `attachmentPlan` reads as the mode plus why the file is not held. A forced
  `on_demand` row never goes `search`. An over-budget file's guidance keeps `pattern`
  first even in `search` mode, because naming `query` first cost Haiku 5.5 more tokens
  at the same answers. A reference-class document keeps `query` first, as before.
- **The conversation's on-demand set.** `plan_conversation` judges the conversation's
  earlier document rows on the turn's model. Each row is counted if it is
  reference-class, forced on demand, or one that model could not hold on its own.
  This turn's `on_demand` and `search` files are added. A file the turn that attached it
  sent on demand only because the budget was shared is counted as held, so the
  estimate errs low. The result goes on `attachmentPlan.conversation` (`documents`,
  `searchable`, `tokens` at the model's factor, `steer`, `reason`).
- **The steer.** When the set has at least `SEARCH_STEER_MIN_DOCUMENTS` (9) documents and
  any of them is searchable, the turn's user message gets one line. It says how many
  documents are read on demand and how many are indexed, and it says to call
  `document_read` with `query` and no `upload_id` first, because one search covers
  every indexed document. The line has counts and no names. It is on every turn the
  planner steers, so a conversation whose earlier turns said `pattern` first is told
  what changed. It is never in the system prompt or a tool spec. No tool spec changed:
  `document_read`'s `query` argument already existed under `ATTACHMENT_KB_ENABLED`.
  So `toolConfig` and the system prompt are byte-identical, and the line only adds to
  this turn's message, which is append-only history.
- **The read.** The set needs the conversation's file rows, which the route had not
  read. One `SessionIndex` Query runs in a worker thread, started before attachment
  resolution and awaited at message assembly. So it overlaps the S3 fetches, the
  model resolution and the agent build. It runs only under the `token` profile with
  the KB on, never for a brief, a resume or a continuation, and it keeps the caller's
  rows only. The route logs the await's wait (`attachment conversation set: …
  wait_ms=`), which is the read's only cost to the first token.
- **The threshold (the overflow readout, 2026-11-11).** The overflow cells grow a set
  two ~30k-token dossiers a turn to 2, 4 or 8, then ask for an unnamed fact from an
  earlier one. Both arms answered 36/36. Steering to search cost more input tokens on
  Haiku 5.5 at every size (+31% to +42% a sample) and on Sonnet 4.6 at 2 and 4 (+5% to
  +9%). It saved them only on Sonnet 4.6 at 8 (−10%, and the last turn took 4.0 s instead
  of 8.8 s). A `query` result is up to five 2,000-character chunks, and it stays in the
  history. On a question that names its subject, it costs more than the `pattern` lines
  it replaces. So the threshold sits above every set measured. A question with no
  distinctive term, a scanned document, and a smaller `query` result are the cells to
  run before steering is turned on at any size
  (`docs/testing/attachment-overflow-search-2026-11.md`).
- **The eval arm.** `deliveryOverride = "search"` forces a fixture into the KB
  whatever its size (`indexes_for_search`) and turns the conversation's steer on.
  `on_demand` keeps the file out of the KB and the steer off. A set holding both is
  steered.

### 4.3.1 Images: the model copy (phase 4b, built)

`apis/shared/files/image_downscale.py`, run by app-api when an image upload
completes (presign, Drive import, folder refresh), before the row turns READY, in
the `token` profile only. The `legacy` profile reads nothing and stores nothing,
and keeps its 4 MB image limit.

- **Target.** The largest size any curated model reads: Claude 4.7 and later,
  2,576 px on the long edge and 4,784 visual tokens (one per 28 × 28 px patch;
  Anthropic's vision docs, read 2026-11-10). Every other curated model reads less
  and resizes on its side. An image larger than either limit is scaled, aspect
  kept, to the largest size inside both. That is also under the 3,000 px limit
  Anthropic applies to every image in a request with more than 20 image and
  document blocks, so a message of 20 images never meets it.
- **Bytes.** At most 3.7 MB raw, under Bedrock's 5 MB base64 limit (3.93 MB raw).
  A JPEG stays JPEG (quality 85, then 75, 62, 50). Anything else stays PNG while it
  fits, so a screenshot's text stays sharp, then becomes JPEG, or WebP when it has
  transparency. If no quality fits, the size shrinks by 0.8 and the ladder repeats.
- **A compact copy beside it.** Claude's standard tier (every model before 4.7):
  1,568 px and 1,568 visual tokens, at most 340 KB. Twenty of them are 6.8 MB, so
  a message's images always fit the 7.0 MB combined budget that protects the
  AgentCore Memory event, and far under the 32 MB
  request. The planner sends it when the high copy does not fit (§4.4.1). It is
  made from the uploaded bytes, never from the high copy, so it too is a pure
  function of the input.
- **Upright, first frame, no EXIF.** The EXIF orientation is applied and the EXIF
  block dropped. The ICC profile is kept. An animation sends its first frame, as
  Bedrock would.
- **Deterministic.** Fixed resampling (Lanczos), fixed encoder settings, no
  timestamps: the same bytes give the same copy, in a fresh process too (a test
  pins this). Phase 4a's image handles restore from the stored copy, so a restored
  turn sends the bytes the first turn sent.
- **Where it lives.** `…/{upload_id}/_derived/model-image.{jpg,png,webp}` and
  `model-image-compact.{…}`, with the other sidecars: deleted with the file, and excluded from the attachments-KB
  delete rule. The row's `modelImage` map records `{version, key, mimeType,
  sizeBytes, width, height, sourceWidth, sourceHeight, downscaled, compact}`, where
  `compact` is `{key, mimeType, sizeBytes, width, height}`. An image already inside
  a tier's limits is sent as uploaded at that tier, and that tier's key is then the
  original's. `file_resolver.model_image_source(meta, variant)` is the one reader
  (`variant` is `high` or `compact`): the turn sends `modelImage.key` with its `mimeType`, and the
  original for a row without one.
- **Admission.** An image up to 20 MB is accepted. One that cannot be decoded is
  still accepted when it is within the general 4 MB limit (sent as uploaded, as
  today); over it, the upload is refused with a message naming the file. A source
  over 100 MP that is not a JPEG is refused as undecodable (a JPEG is decoded at a
  reduced scale, so a 108 MP phone photo is fine). Quota counts the uploaded bytes.
- **Cost.** Nothing reaches the prompt beyond the image itself. Decoding runs on
  app-api's upload path, never the turn path: about 0.2 s for a 28 MB 6000 × 4000
  JPEG on a laptop.

### 4.4 Limits a user sees

| Limit | Proposed | Today |
|---|---|---|
| Files per message | 20 | 5 |
| Images per message | 20 | 5 |
| Per file, documents | 50 MB | 4 MB, or 50 MB with the large-document flag |
| Per file, spreadsheets and decks | 25 MB | 4 MB and 25 MB |
| Per file, images | 20 MB before downscale | 4 MB |
| PDF pages | 1,000 | none |
| Per user | Storage quota, unchanged | 1 GB |

Served by `GET /files/limits` on app-api (session-cookie auth), computed from the
same constants the planner and admission use. The SPA and the TUI read it and drop
their mirrors.

### 4.4.1 The raised limits in the `token` profile (phase 4b, built)

The `token` profile carries the §4.4 limits as profile fields, and `GET /files/limits`
serves them (`filesPerMessage` 20, `imagesPerMessage` 20, `pdfMaxPages` 1,000,
`maxBytes.image` 20 MB). The SPA and the TUI already read that body, so neither
needed a new constant. Documents keep 50 MB through the large-document pipeline, and
spreadsheets and decks keep their 25 MB. The `legacy` profile is unchanged (5 files,
4 MB images, no page rule), and its table digest is the one it had before.

**Per request, images first.** One turn's native blocks share one byte budget: 16 MB
raw, less the native bytes a warm agent's history will send again. The 16 MB is
21.3 MB of the probed 32 MB request on the wire, which leaves about 10 MB for the
text of the history, the system prompt and the tools.

- **The 7.0 MB combined budget no longer applies here.** It protected the AgentCore
  Memory event while the persisted user message carried the bytes. Phase 4a's handles
  replace every document and every image sent from a stored copy, so the token profile
  dropped it (`inline_total_max_bytes = 0`). The `legacy` profile keeps it.
- **The 7 MB still holds the bytes Memory keeps** (`persisted_inline_max_bytes`). An
  image posted as base64 `files` has no upload row, so nothing names a stored copy and
  it is persisted with its bytes. Those images share 7 MB, and one over it is dropped
  and named. Only headless callers send `files`; the SPA and the TUI upload first.
- **The warm history counts first.** A warm agent keeps every earlier native PDF and
  image in `agent.messages` as bytes. Offload swaps a document for its digest only
  after its pin, and only when the prefix rewrite is free. So the route counts those
  bytes (`held_bytes.held_native_bytes` over the newest live agent for
  `(session, user)`, a `len` walk with no decode and no I/O) and the planner takes
  them out of the 16 MB (`ConversationFacts.held_native_bytes`). Without that, two
  warm turns at 16 MB each would send about 45 MB of base64, which Bedrock refuses as
  `Input is too long`. Strands then trims the front of the live history to recover,
  dropping turn 1 and rewriting the cached prefix. Only a turn with attachments counts
  it (`_warm_history_native_bytes` returns 0 without them). A cold turn counts 0, because its
  restore replaces every document with its digest. The `C#` row's `attachmentPlan`
  carries `heldNativeBytes` when it is non-zero.
- **What it bought.** On 2026-10-30 five image-heavy PDFs (5.7, 3.9, 0.17, 4.04 and
  2.7 MB) reached a prod turn. The 4.04 MB one pushed the first fit past 7 MB and went
  `over_budget_reference`, and the model never read it. Under the request budget every
  PDF under the 4 MiB per-file limit goes native, 10.8 MB together. The 5.7 MB one
  still goes on demand.

The planner places images first, because an image has no other mode, then documents
in attachment order:

1. Every image goes at its `high` copy when they all fit, else every image at its
   `compact` copy (§4.3.1). Twenty compact copies are 6.8 MB, so an uploaded image
   fits unless a warm history already holds most of the request; then it is dropped
   and named rather than sent past the payload. A model that reads Claude's standard tier (every Claude model before
   4.7) is sent the compact copy whatever the budget, because that is what it would
   downscale to: the same tokens, fewer bytes. The entry's `variant`
   (`high` or `compact`) is on the cost row, and phase 4a's image handle records it,
   so a restored turn re-sends the same bytes.
2. A document that does not fit goes `on_demand` (`over_budget_reference`) when it
   has a row, as an over-budget document already did.

**What an image's `on_demand` is.** For an uploaded image the compact copy is the
overflow mode, so `on_demand` is never reached: no image reader is added to
`document_read`. That reader would change `toolConfig` for every image session, the
rotation class the `document_read` gate was hardened against. Only an image with no
upload row and no stored copy, sent as base64 by a client, can still be dropped over
the budget (`over_budget`), as before.

**An image costs its patches.** In the model's tokens: one per 28 px patch of the
copy sent, capped at 4,784 at Claude's high tier and 1,568 at the standard tier. Without
a stored copy, the cap itself. This replaces the flat 1,500.

**PDF pages.**

- Up to the model's probed page limit (100 or 600), a PDF goes native within the budget.
- Above it, a PDF with a text layer goes `text` within the budget (`pdf_page_limit`),
  else `on_demand`.
- Native pages are also counted across the turn. A second PDF that would take the
  turn past the model's page limit goes `text` (`request_page_limit`), or `on_demand`
  without a text layer. Under today's budgets this cannot bind (25k–50k tokens is at
  most 32 pages), but it holds if a budget is raised.
- **Admission.** Over 1,000 pages is refused when the upload completes. The message
  names the file, its pages and the limit: "handbook.pdf has 1,200 pages. A PDF can
  have at most 1,000 pages; split it and attach the parts." PDFium counts the pages
  through ranged S3 reads (`pdf_page_count.S3RangeReader`, 256 KB blocks, at most
  8 MB). A 1,200-page PDF is one or two GETs, and no PDF is held whole in app-api.
  The count is stored on the row as `pageCount`. A PDF whose count cannot be read is
  admitted, and its facts decide later.

**Before a PDF's facts land (`facts_pending`).** Phase 3 sent such a PDF by today's
byte rules, so a 159-page PDF went native at about 320k tokens. Now it is judged by
its pages: the admission `pageCount`, else `ceil(bytes / 25 KB)`. That divisor is low
on purpose, since a text page is 3–30 KB, so the estimate errs towards more pages.
Each page is costed at its page image (1,565) plus a full prose page of text (1,000
`tokens.text` at the model's factor). That is above the measured 960, so a pending PDF
is never judged cheaper than it is. Native when within the page limit and the budget,
else `on_demand` (`facts_pending`). A non-PDF document without facts keeps phase 3's
rule.

**The resolver reads concurrently.** B4's S3 GETs ran one after another on the event
loop, so twenty files were twenty round trips before the first token. They now run in
worker threads, together, in attachment order. An image's compact copy is fetched
beside its high copy, so the plan never reads after it decides.

## 5. The in-context budget

The planner needs one number per model: how many attachment tokens a conversation
may hold in context.

### 5.1 What governs it today

Nothing names this number, so the compaction ceiling sets it by default.
`CompactionPolicy.resolve` (`agents/main_agent/session/compaction_policy.py`) gives
every model `ceiling = min(0.5 × window, 100k)`, a floor of 25% of the ceiling and a
hard ceiling of `min(0.7 × window, 1.5 × ceiling)`. Every model with a window of 200k
or more therefore gets 100k, and a 1M window adds nothing.

The ceiling is compared with the whole input: `toolConfig`, system prompt, history
and documents together. Four consequences for documents:

- **Room for documents is about 50–70k tokens.** A 24-page PDF put turn 1 at 97.8k
  input on dev (Haiku 5.5, 2026-11-07).
- **A single turn is never cut.** An oversized document goes through at full price on
  the turn it arrives and is cut afterwards. That session reached 159.9k on turn 2
  and was cut to 68.5k at the head of turn 3.
- **At the hard ceiling, documents leave.** While the prompt cache is live,
  `_document_offload_reason` returns `hard_ceiling` once the last input reaches the hard
  ceiling, the threshold a parked compaction cut waits for, and the live offload
  replaces every unpinned document of 5,000 tokens or more with its digest. Between the
  ceiling and the hard ceiling a warm turn keeps its documents, so the offload and the
  cut land on one re-write (#2547; before it the offload fired `over_ceiling` at the
  plain ceiling and re-wrote the prefix on its own). A turn past the cache TTL, or on
  another model or Agent, offloads at any size. A compaction cut that
  passes the document's turn removes it as well, and the summary cannot carry it.
- **The estimate was wrong.** `_block_tokens` counted a document block as bytes/4. The
  same session estimated 22k retained against about 62k measured. A `document_read`
  slice is a re-packed PDF of 8 kB for 8 pages, so bytes/4 saw 2k tokens of a slice
  that cost about 29k. And the context breakdown had no `messages` partition while a
  document was inline (CountTokens refuses documents), so the cut was calibrated
  against the whole input. Phase 2 reads the row facts (a native PDF is
  `tokens.text + tokens.native`, a slice its pages' share) and counts the breakdown's
  system/tools split over a stand-in for the attachments: the same cut now estimates
  61.7k. The second forced cut is a separate matter: the turn the cut kept was 62k on
  its own, over the 50k ceiling, and a cut never goes inside the newest turn.

The 100k cap rests on a replay of 20 heavy Sonnet 5 sessions (2026-09-15): $73.70 at
a 100k ceiling against $105.30 at 200k, because a prefix is re-written whole after a
5-minute pause. That evidence is cost only, from chat sessions, where history
compresses into a summary. A document does not. It says nothing about answer quality
with a document held or dropped.

### 5.2 The document budget (adopted 2026-11-10)

The phase 0 ceiling arms answered §11 Q3
(`docs/testing/attachment-delivery-arms-2026-11.md`). Holding a document never beat
reading it `on_demand`: not on the late question, and not on the whole-document
questions (list and count, compare two distant sections, summarise), at any size or
ceiling measured, on Haiku 5.5 or Sonnet 4.6. `on_demand` answered the same questions
with 3–66× fewer input tokens and an equal or faster first token. The one failure
mode was a document held and then cut. So documents get a budget **inside** the chat
ceiling, and the ceiling keeps counting them:

```
document_budget = 0.5 × chat_ceiling          per model
chat_ceiling    = CompactionPolicy.resolve(window).ceiling, compared with the whole input
```

| Model | Catalog window | Chat ceiling | `document_budget` |
|---|---|---|---|
| Haiku 5.5 | 100k (its price tier) | 50k | 25k |
| Sonnet 4.6, and any model with a window of 200k or more | ≥ 200k | 100k | 50k |

- **`document_budget`** is what the `token` profile spends in `native` and `text`
  modes. A file that does not fit what is left goes `on_demand`. Half the ceiling
  leaves the other half for the conversation, so a document under the budget survives
  the turns that matter instead of being cut at turn 3–5.
- **Each file is costed in the model's tokens**, from its row facts (§4.1) and two
  measured constants (§2.1): a native PDF is `pages × 1,565 + tokens.text × f`, and a
  document sent as text is `tokens.text × f`, where `f` is the model's tokenizer
  factor (0.95 for Haiku 4.5 and Sonnet 4.6, 1.40 otherwise). The factor is a table
  in the planner keyed by model id, so it reads nothing on the turn path; an unlisted
  model takes 1.40, which over-counts a legacy tokenizer by about 45% and so errs
  towards the cheaper mode. Without facts the planner falls back to the bytes, as
  compaction does.
- **What the budget is spent against.** Phase 3 spends it per turn: the conversation's
  earlier attachments are already governed by compaction and the offload, which count
  them. Counting the documents a warm conversation still holds needs the live message
  list, which the route does not have before the agent is resolved. Phase 5 does not
  count what is held. It counts what is *not* held: the conversation's on-demand set,
  judged from the session's file rows on the turn's model. Above a size, it steers
  that set to `search` (§4.3.2). The budget itself is still per turn.
- **The compaction ceiling, the hard ceiling and the offload are unchanged.** A
  document over the ceiling is cut or offloaded exactly as today; the budget only
  makes that rarer by not holding a document the ceiling cannot keep.
- **Not adopted:** subtracting held documents from the chat ceiling. It held Sonnet
  4.6's 80k document to turn 6 at 28× the tokens of `on_demand` for the same answers,
  and on Haiku 5.5 it changed nothing, because the hard ceiling still counted the
  document. The measurement switch that implemented it is deleted (§9.1).
- A catalog field could override the budget per model. Not built in phase 3; the
  formula is the only source until a readout asks for an override.
- **The 1M models keep 50k** (2026-11-17, `docs/testing/attachment-budget-1m-models-2026-11.md`).
  Opus 5.5 and Sonnet 5.5 were measured on five- and ten-PDF comparison sets (34 and 150 pages) at
  today's budget, at the planner's split for a 200k budget, and with every file held. Every arm
  answered every cross-document question, and no on-demand file went unread in 60 sample-turns.
  Holding cost 2–7× as much per session with a cold return, and made the first token 2–4× slower.
  So no per-model ceiling and no multi-document budget are adopted, and the override stays unbuilt.

## 6. Persistence and the prompt cache

### 6.1 What stays the same

- `text`, `on_demand`, `search` and `tool` content is plain text rendered once into
  the persisted user message and never rewritten, as reference attachments are today.
- Rendering is a pure function of the file's bytes, so the prefix is byte-stable.
- No parse runs on the event loop. After the model is known, the route renders the
  turn's new attachments in worker threads (`_prerender_documents_as_text`), and the
  projection reads the text from a memo keyed by the bytes' content
  (`apis/shared/models/document_cap.py`). A miss renders in place and gives the same text.
- Offload and rehydration are unchanged: a native PDF is replaced by its digest when
  the rewrite is free, and on every restore.
- Nothing reaches the system prompt or `toolConfig`. `document_read`'s spec is already
  constant per deployment.

### 6.2 Handles instead of bytes in the persisted message

`_strip_document_bytes` (`turn_based_session_manager.py:2485`) runs on every restore
and replaces each document block with its digest. The persisted document bytes are
read back for one purpose only: building a digest lazily when the row has none. Once
every document is prepared at upload (§4.1), that purpose disappears.

So the message written to AgentCore Memory carries a handle (upload id, name, size)
in place of document bytes, while the live `agent.messages` keeps the bytes for the
warm agent. This removes the 10 MB event constraint for documents, and with it the
7 MB budget. (The budget was lifted under the `token` profile once images had handles
too, §4.4.1. The 7 MB kept only the copyless images, and the warm history's bytes
came out of the request budget instead.)

Images differ: they survive restore as bytes today. With a handle, restore fetches
them from S3. That fetch must be byte-identical (the stored, downscaled object),
must overlap the agent build, and must be measured against the TTFT budget before
it merges.

This subsection is the riskiest change in the spec and is verified separately (§11, Q1).

**Built (phase 4a, documents).** While the `token` profile is active
(`attachment_plan.persist_document_handles`), `TurnBasedSessionManager.append_message`
writes a copy of the user message in which each top-level document block's `source`
is `{"attachmentHandle": {"version": 1, "uploadId", "sizeBytes", "class"}}`
(`apis/shared/files/attachment_handle.py`). The live message is never touched. The
upload id comes from the rows the route already resolved (`remember_session_uploads`),
matched with restore's own `match_document`, so no read is added; an unmatched block
gets a handle with no id. `rehydrate_documents` reads a handle exactly as it reads
bytes: it matches the same row on name, format and the handle's `sizeBytes` and renders
the same digest or placeholder, so the restored prefix is byte-identical either way
(`test_document_handles.py` round-trips both through the SDK's Memory encoding). The
lazy digest, for a row with no ready digest, reads the row's stored S3 object instead
of the message's bytes. `GET /messages` returns a handle as `{format, name}`.

Measured locally for a 3 MB PDF and a 400 KB docx: the handle costs 26 µs per
message on the persist path, and the `CreateEvent` payload drops from 4.5 MB (a
blob event) to 518 bytes, its JSON encode from 8 ms to 0.04 ms. The persist is
awaited before the model call, so this is a first-token saving, not a cost.

**Built (phase 4a, images).** An attached image is persisted as a handle naming the
stored copy the turn sent: `{"attachmentHandle": {"class": "image", "uploadId",
"variant", "mimeType", "bucket", "key", "sizeBytes"}}`. The variant is the `high` or
`compact` copy `image_downscale` wrote, or the original for a legacy row
(`file_resolver.model_image_source`). The route records each sent copy
(`_remember_sent_images`: its key, size and first and last 48 bytes, from the
base64 ends only), and the persist matches a block to it on size, head and tail,
so nothing is decoded or hashed. An image with no stored copy (a direct attachment)
keeps its bytes. Restore (`agents/main_agent/session/image_restore.py`, first in
`initialize`) reads every handled image in one concurrent batch (8 threads) and puts
back exactly those bytes. A key outside the user's own `user-files/{user_id}/`
prefix is never read. An unreadable or resized copy becomes `[Image unavailable:
upload_id=…]`. `image_restored` on the ledger carries count, bytes and
milliseconds. `test_image_handles.py` pins byte identity through the SDK's Memory
encoding.

Only a restore pays the read (a cold agent with images in its history, never a
warm turn). The attaching turn gets faster: its `CreateEvent` no longer carries the
images (20 compact copies were up to 6.8 MB, a blob event awaited before the model
call). The restore's added first-token latency is measured on dev at ~10 images and
stated in the PR, and the developer driving the change accepts it before merge.

What still carries bytes: `document_read` slices inside tool results (re-sent on
restore, bounded by the tool's cap), and images with no stored copy.

**After compaction.** Restore re-sends only the history after the compaction
checkpoint, so an image in a summarized turn is no longer in the request, handle or
not. A document beside it stays reachable through `document_read`; until
2026-11-13 the image did not (dev QA: eight PNGs, a 364-page PDF and eleven text
files on Haiku 5.5, cut after turn 2; on turn 3 the model read the PDF and said one
PNG "isn't attached"). `document_read` now lists the session's images under
`images` and, given an image's upload id alone, returns its stored compact copy as a
native `image` block (`document_read.read_image`; the high copy, then the original,
when the row has no compact one). It takes its share of the round's byte budget like
a page read, and a text-only model is told it cannot view it. The image rides the
tool result, which Memory keeps with its bytes, so a restore re-sends it byte for
byte. Nothing runs before the first token and nothing is re-sent per turn: the read
happens only when the model asks. The tool's description names images, which moved
its spec once per deployment: +32 tokens on CountTokens (Haiku 4.5; 664 → 696 without the KB, 837 → 869 with it).

Image-only sessions get the tool too (2026-11-14). Its gate
(`_session_attachment_kind`) answers `documents`, `images` or nothing from the one
upload-row query it already ran, with the turn's own uploads classified the same way
(`_resolved_files_include_an_image`) and a handed-over image counted by its hint
(`file_kinds.KIND_IMAGE`), so the attach turn, a later turn on another microVM and a
resume all agree and `toolConfig` cannot flap (the rotation class above came from
the turn and the query disagreeing, not from images as such). An image-only session
gets `document_read` alone (`verify_sources` needs a document); the cache key
carries `"images"` for it and keys every other session exactly as before. Only
`documents` is memoized, so an image session still queries per turn, as it did.
Cost: the tool's spec in that session's `toolConfig` from its first image (696
tokens on Haiku 4.5's CountTokens, 869 with the KB; Haiku 5.5 has no CountTokens, and
turn 3 of the image-only case measured 6,144 input tokens on dev against 5,015
without the tool, so ~1,130), read from cache on later turns;
a first image on turn 2 or later rewrites the prefix once, as a first document does.
The regression cases are `attachment_tools.image_after_compaction` (the QA repro:
sixteen ~4.8k-token badge images and a memo, cut after turn 2 at ~84k input on
Haiku 5.5) and `attachment_tools.image_only_after_compaction` (cut at ~82k; on develop the
model answered "I don't have access to the image contents").

## 7. Flags

| Change | Flag | Why |
|---|---|---|
| Phase 0 telemetry, phase 1 extraction, `GET /files/limits`, the fixes in §1.3, phase 6 removal | none | No behaviour change, or a fix |
| Prepare every document at upload | `LARGE_DOCUMENT_ATTACHMENTS_ENABLED` (existing) | Same pipeline, same resources; more invocations |
| Token-based selection, raised limits, handles in persisted messages | `ATTACHMENT_PLAN_ENABLED`, default off, on in our dev and (from 1.36.0) prod; SPA `features.attachmentPlan` | Widens what users can do and what a turn can cost |

Whether the last row is one flag or two is the driving developer's call. Either way
the flag selects a limits profile and retires in phase 6 (§9.1).

## 8. Measurement

### 8.1 What exists

- `backend/scripts/eval_harness.py` and `apis/shared/evals/`: real turns on dev as the
  eval user, JSON cases, planted-fact scoring, k=3 with an exact McNemar test against
  a per-model baseline, ledger publishing, a nightly track.
- Fixtures register uploads directly (`evals/fixtures.py:74`, `:105`) and wait for
  preparation and indexing.
- `document_qa` has 24 cases: small Markdown and text, large documents (including a
  scanned PDF), Word tables and tracked changes, a native PDF, HTML, two attachments,
  by-reference overflow and a follow-up turn.
- `attachment_tools` has 12 cases: images, spreadsheets, a CSV, decks and mixed sets.
- Neither family varies the delivery mode, the document's size in tokens, or the
  ceiling for the same question.
- Each `C#` cost row already carries `documentsAttached`, `documentTokens`,
  `documentDigests`, `documentReads`, `documentMime` and `cacheStatus`.

### 8.2 What is missing

| Gap | Fix |
|---|---|
| The delivery decision is not recorded | Write `attachmentPlan` on the turn's `C#` row: per file, `mode`, `class`, `tokens`, `reason`. Ids and numbers only. Written after the stream with the row's other fields |
| The eval runner drops timing | `apis/shared/harness/sse.py` keeps `turnDurationMs` and first-token time from the final `metadata` frame |
| No way to hold the question fixed and vary the mode | A fixture-only `delivery` value on the file row forces a mode. Only a direct row write can set it; no request field, no user surface |
| Upload admission is not exercised | An opt-in fixture path through presign, PUT and complete |
| `summarize_calls` omits the document fields | Extend `apis/shared/evals/calls.py` |

### 8.3 Hermetic surface

A table test of `plan_attachments`: file facts × model facts → expected plan, with
the table's digest pinned the way tool-spec digests are. It runs in CI with no model
call and fails on any unintended change to who gets what.

### 8.4 Eval family `attachment_delivery`

The same planted-fact questions run under forced arms, so a mode's effect is
separated from the document's.

| Dimension | Values |
|---|---|
| Type | pdf, docx, html, md, txt, csv, xlsx, pptx, png |
| Size | ~5k, ~30k, ~80k, ~150k, ~300k tokens; a set that exceeds any budget |
| Content | Prose, table, scanned, chart or figure |
| Count | 1, 5, 20; and comparison sets of 5 and 10 PDFs whose question needs every file (`compare_*`) |
| Question | Lookup, cross-document, absent fact, visual, follow-up after the cache expires |
| Arm | `native`, `text`, `on_demand`, `search`, and `auto` (the planner) |
| Ceiling | 100k (today) and 200k. Phase 0 also ran 100k with documents excluded; that arm was deleted with §5.2's subtraction |
| Model | The default Haiku and one larger model |

Not every cell is run. The gating set is the cells where two arms are both legal for
the file; the rest are advisory.

**The ceiling arms.** These answer whether a document held in context beats one read
on demand, and at what size. They run only the cells that can tell the arms apart:

- One document of 30k to 300k tokens, `native` or `text` against `on_demand`.
- Six turns: three lookups, then a question whose answer is in the document and was
  not asked before, after the document's turn has left the protected tail.
- Two paces: every turn inside the cache TTL, and one pause past it before turn 5.
- Each ceiling is set per run through the existing `COMPACTION_CEILING_CAP_TOKENS`,
  on a local stack or a dev session pinned to the run. Phase 0's third arm, 100k with
  held documents subtracted from the chat ceiling, ran behind a measurement switch that
  was deleted once the readout dropped the subtraction (§5.2).
- A model with a price tier at 100k runs the 100k arms only.

The late question is the one that matters. It passes under `on_demand` whatever the
ceiling, and under `native` only if the document is still held or the digest is
enough. The readout is the size at which holding stops paying: where the late
question's pass rate is no better than `on_demand` and the cost per sample is higher.

### 8.5 What is reported

| Measure | Definition | Source |
|---|---|---|
| Quality | Pass rate per class × arm × model, paired against the baseline | Deterministic scoring; judges advisory |
| Cost | Dollars per sample; second-turn and cold-turn `cacheStatus`; attachment tokens in context; cuts and offloads per sample, with their reason | `C#` rows, `compactionEvents` |
| Speed | First token, turn duration, upload-to-usable time | Runner timing; fixture staging |

A limit is raised only when `auto` is not worse than the best legal arm on quality
for the affected cells, and the cost and first-token deltas are stated in the PR.

## 9. Phases

| Phase | Content | Behaviour change |
|---|---|---|
| 0. Measure | §8.2 and §8.4, including the ceiling arms; baseline today's behaviour on dev; the two Bedrock probes (§2.1) | None |
| 1. Extract | `plan_attachments` reproducing today's rules, with §8.3; `GET /files/limits`; SPA and TUI read it; the fixes in §1.3 | Fixes only |
| 2. Facts | Prepare every document at upload; one estimator; compaction and offload read row facts | Estimates change |
| 3. Tokens | The ladder in §4.3 and the document budget in §5.2 behind `ATTACHMENT_PLAN_ENABLED`; values from the phase 0 readout (half the chat ceiling, per-model tokenizer factors) | Yes, flagged |
| 4. Limits | Handles in persisted messages; 20 files; PDF page rules; image downscale | Yes, flagged |
| 5. Overflow | Over-budget sets indexed and steered to `search` (§4.3.2): `indexes_for_search` widens KB eligibility under the `token` profile; `search` mode; the conversation's on-demand set and its steering line; the `search` eval arm and the `overflow_*` cells. Built and validated on dev (2026-11-11). The overflow readout set `SEARCH_STEER_MIN_DOCUMENTS` to 9, above every set measured, because steering did not save tokens at 2–8 documents. Search is unavailable in a fork (it predates phase 5; follow-up) | Yes, flagged (`ATTACHMENT_PLAN_ENABLED`) |
| 6. Retire | Delete the legacy profile, the flags and knobs it absorbed, and their tests and docs (§9.1) | None intended |

Phases 3 to 5 each end with an `attachment_delivery` run and a release-ledger readout.

### 9.1 Removal

A consolidation that only adds leaves two systems. Three rules keep this one from
doing that.

1. **The flag selects a limits profile, never a code path.** From phase 1 the planner
   is the only selector. `ATTACHMENT_PLAN_ENABLED` off means the planner runs the
   `legacy` profile (today's byte rules, expressed as planner inputs); on means the
   `token` profile. There is no second selector to keep alive, and the table test in
   §8.3 covers both profiles.
2. **A phase is not done until its rows below are done.** Removal ships in the same
   PR as the replacement, or in the phase's last PR.
3. **One place decides.** An architecture test, modelled on
   `test_attachment_kb_retrieve_boundary.py`, fails if anything outside
   `apis/shared/files/attachment_plan.py` chooses a delivery mode or reads a limit
   constant directly.

Usage counts are from `develop` at e39c6a9d1.

| What goes | Where it is today | Phase | Condition |
|---|---|---|---|
| `_apply_message_file_cap`, `_apply_inline_byte_budget`, `_partition_attachments` | `inference_api/chat/routes.py`; pinned by 4 test files | 1 | Planner's `legacy` profile passes the table test with the same outcomes |
| Admission rules that restate the turn's rules | `app_api/files/service.py` (`max_size_for`, the count check) | 1 | They call the planner's limits. **Done:** `upload_limits` / `upload_size_limit` in the planner; `inline_persist` reads them too |
| `test_inline_budget_by_reference.py`, `test_attachment_turn_guard.py`, `test_large_document_turn_path.py`, `test_presentation_attachment_carveout.py` | `backend/tests/apis/inference_api/` | 1 | Selection cases move to the table test; what remains tests the route's wiring only |
| SPA limit constants and the per-rule checks | `file-upload.service.ts`, `inline-attachment-budget.ts` and its spec, `chat-input.component.ts`, `composer-add-menu.component.ts` | 1 | `GET /files/limits` is read at load. One built-in fallback object remains, so the composer can judge a drop before the fetch answers. **Done:** `AttachmentLimitsService` and `FALLBACK_ATTACHMENT_LIMITS` (`attachment-limits.ts`); the inline-budget notice and the folder count read it as well, and the TUI checks the same numbers before `/attach` |
| The bytes/4 document estimate | `_bytes_tokens` for document blocks, `compaction_policy.py` | 2 | Compaction reads row facts. **Done:** `_bytes_tokens` is gone; every document block goes through `DocumentIndex.block_tokens` (`agents/main_agent/session/document_estimate.py`), priced at the turn model's tokenizer factor and page-image cost from `apis/shared/files/tokenizer_costs.py`, the planner's own numbers (text in the same estimate scales the same way, so calibration keeps the measured ratio) |
| `estimate_document_tokens` as a primary source | `apis/shared/files/document_tokens.py`; 3 callers in `agents/main_agent/session/` | 2 | Callers read row facts. The function stays as the fallback for a file row written before phase 2. **Done:** offload, slice ageing, rehydration and the cost row's footprint read `apis/shared/files/document_estimate.py`, which falls back to it |
| The ceiling-subtraction measurement switch (`AGENTCORE_MEMORY_COMPACTION_CEILING_EXCLUDES_DOCUMENTS`, `chat_input_tokens`, `held_document_tokens`) and the `100k_documents_excluded` eval ceiling | `compaction_policy.py`, `compaction_models.py`, the session manager, `evals/cases.py`; one test file | 3 | **Done:** deleted, because the readout dropped the subtraction (§5.2) |
| `CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` and `CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` | 5 source files, 4 test files, `config.ts`, two constructs, `config.test.ts`, `platform.yml`, `.env.example` | 6 | Text is the `token` profile's rule. The `legacy` profile reads the flag until then |
| `_prerender_documents_as_text` and the per-call projection's own selection | `routes.py`, `apis/shared/models/document_cap.py` | 6 | The planner names the files to render; the projection keeps only the rendering |
| `INLINE_DOCUMENT_MAX_BYTES`, `INLINE_ATTACHMENTS_MAX_TOTAL_BYTES` | `apis/shared/files/models.py`; 4 and 5 source files, 8 and 5 test files | 6 | Their causes are gone: text removes the 4.5 MB limit, handles remove the 10 MB event limit. **Partly done:** the `token` profile no longer applies the 7 MB to its inline set (§4.4.1). It still reads the constant as `persisted_inline_max_bytes`, for images posted with no upload row, whose bytes stay in Memory. The constant goes once those images get a stored copy, or once `files` refuses them |
| `inline-budget-notice.component.ts` | SPA | 6 | No per-message byte budget remains to explain |
| `MAX_FILES_PER_MESSAGE`, `LARGE_DOCUMENT_MAX_BYTES`, `TEXT_ONLY_DOCUMENTS_MAX_CHARS` as module constants | `models.py`, read in 6, 2 and 3 source files | 6 | They become fields of the limits profile. The environment overrides stay, read in one place |
| The `legacy` profile and `ATTACHMENT_PLAN_ENABLED` itself | Planner, `feature_flags.py`, CDK, `platform.yml`, three environment files | 6 | See below |

**What stays, on purpose.**

- `LARGE_DOCUMENT_ATTACHMENTS_ENABLED`, `ATTACHMENT_KB_ENABLED`, `FOLDER_ATTACHMENTS_ENABLED`
  and `FOLDER_SYNC_ENABLED`. Each gates resources or spend a deployment may not want.
  The planner takes them as inputs (which modes exist), and nothing else branches on them.
- The `DOCUMENT_OFFLOAD_*` values. Offload is unchanged by this spec.
- The fixture-only `delivery` value. It is permanent eval surface. A test pins that no
  request field can set it.
- **Reading document bytes from a persisted message.** Messages written before phase 4
  carry bytes, and no backfill is proposed. The read path can go once AgentCore Memory's
  event retention has passed since phase 4 reached production; confirm the retention
  period before deleting it.

**The flag's kind.** `ATTACHMENT_PLAN_ENABLED` is promoted as a **rollout switch**, not
a feature switch. What a deployment may reasonably want to choose is the limits, and
those are the profile's overridable values. Keeping the flag would keep the `legacy`
profile, its tests and its absorbed knobs alive for ever. Its retirement condition is
the default: shipped in a production release, two weeks there never flipped, and the
readout recorded. It gets a line in #1798 when it is turned on in prod and in #1422
when it is promoted.

`CONVERSE_DOCUMENTS_AS_TEXT_ENABLED` is a **rollout switch** too. It has been on in our
dev and prod since 1.34.0 and is off by default. It retires in phase 6 (the row above),
when text becomes the `token` profile's rule for every deployment, not when its own
default flips.

**Phase 6 also updates:**

- `CHANGELOG.md`, a `Removed` entry naming every variable above, with the profile
  value that replaces it.
- The docs-site flag table, the flag line in `CLAUDE.md` and `.env.example`.
- A superseded note at the top of `large-document-attachments.md`,
  `document-context-offload.md` and `drive-folder-attachments.md` for the sections
  this spec replaces, and `docs/feature-summaries/FILE_UPLOAD_IMPLEMENTATION.md`.
- The Runtime's environment: removing the text flag frees its bytes of the V2 budget.

## 10. Risks

| Risk | Mitigation |
|---|---|
| The budget lets more be held than today | It sits inside the chat ceiling, which still counts documents, so total input stays under the size the 2026-09 replay priced. The cold-cache offload is unchanged, so a held document is never re-written after a pause; cold-turn cost is a reported measure |
| The budget compares a wrong document size | It reads row facts (phase 2), never bytes/4, at the model's measured tokenizer factor (§2.1); an unlisted model is over-counted, which only sends a file `on_demand` sooner |
| A per-turn budget lets several turns each attach up to it | Compaction and the offload still govern what the conversation holds; phase 5 indexes the on-demand documents, and its `search` steering is held above 8 documents until a cell shows it pays (§4.3.2) |
| Steering to search costs more than it saves | Measured: at 2–8 documents it did, on Haiku 5.5 at every size and on Sonnet 4.6 below 8, so the threshold is above the measured range (§4.3.2) |
| Search does not reach a fork's documents | The fork's rows belong to the root and KB search filters on the caller's session id, so the model falls back to `pattern` (seen on dev; the answer was correct). Follow-up: scope search to `rootSessionId`, as #2000 did for rehydration |
| Phase 5 indexes documents the KB never held | Bounded by the per-user 500 MB cap and the 30-day eviction, as before. Only a document the smallest curated budget cannot hold qualifies, and each is under the 4 MB inline limit. On dev's last 30 days (2026-11-10), 7 of 61 such documents with facts qualified, 5.3 MB in all: about $0.03 a month at $5/GB-month, against 363 MB ($1.81) of reference-class documents already indexed. Ingest is included in the managed KB's storage price; a search is $0.001 |
| The steering line costs tokens every turn | About 70 tokens in the user message, and only on turns whose set is over the threshold with something searchable. It is append-only history, so it never rewrites the cached prefix |
| Text mode loses layout a native docx block kept | The docx and html arms compare `native` and `text` in phase 0 before the rule changes |
| Image restore from S3 adds first-token latency | Measured at realistic scale and accepted explicitly, or images keep bytes in Memory with a lower count |
| Preparing every upload raises Lambda invocations and KB ingest | Small files skip sharding. KB eligibility widened in phase 5 to documents the planner sends on demand, under the `token` profile only (§4.3.2) |
| 20 native PDFs exceed the request payload or the stricter many-image limit | The planner counts native blocks and bytes per request against the probed ceilings, including the native bytes the warm history re-sends (§4.4.1). Not yet counted: a warm history's native PDF *pages* against the per-request page limit, and the images a cold restore re-sends |

## 11. Open questions

1. ~~**Does anything besides the lazy digest read persisted document bytes?**~~
   Answered 2026-11-10: **no reader needs them.** Every reader of a stored message:
   - **Restore** (`_strip_document_bytes` → `rehydrate_documents`) replaces each attached
     document with its digest or a placeholder, matched on name, format and size. The
     bytes were read only by the lazy digest, which now reads the row's S3 object.
   - **`GET /messages`** (`apis/shared/sessions/messages.py`) base64-encoded the bytes
     into the response, but no client reads them. The SPA builds attachment cards from
     the `[Attached files: …]` marker and the session's file rows
     (`message-map.service.ts`); the TUI reads `name` and `format` only
     (`aps_tui/client/catalog.py`). A handle is returned as `{format, name}`.
   - **Share snapshots and share forks** (`shares/service.py`) keep the document's name
     and drop the block. **Export** (`export_targets/render.py`) writes a placeholder
     with the name. **Handoff excerpts** (`handoff/excerpt.py`) write a name line.
   - **Fork** (`fork_service._copy_messages`) copies stored messages verbatim, so a
     handle is copied as a handle and the child restores it like any other.
     `_seed_forked_conversation` seeds from the parent's live list, which keeps bytes.
   - **Rewind** hides spans and reads text only. The **conversation archive** and index
     store text only. **Voice** keeps only text blocks of the text history
     (`strands/bidi/models/bedrock.py`).
   - **Handoff briefs**, **offload**, **slice ageing**, **context attribution**, the
     **ledger** and the **cost row footprint** read the live list, never Memory.
   - **Admin views** read `C#` rows and session metadata, never message content.

   The one stored document that is re-sent is a `document_read` slice inside a tool
   result. It keeps its bytes (§6.2).
2. **Per-file cap.** This spec holds 50 MB, which the prepare pipeline is measured for.
   500 MB is a different pipeline (streaming preparation, memory, shard counts).
3. ~~**The document budget per model, and whether the chat ceiling excludes documents.**~~
   Resolved 2026-11-10 by the phase 0 readout
   (`docs/testing/attachment-delivery-arms-2026-11.md`): holding a document never beat
   `on_demand`, so the chat ceiling keeps counting documents and `document_budget =
   0.5 × chat_ceiling` per model, costed in that model's tokens (§5.2).
4. ~~**Bedrock's PDF page and payload ceilings for 1M-context models.**~~ Resolved by
   the phase 0 probe (§2.1). The page ceiling is per model, set by its window: 100
   at 200k and 600 at 1M. The planner reads it from the model's facts, not from one
   constant. The payload ceiling is 32 MB on the wire, which is about 24 MB of raw
   bytes, for every model probed.
5. **Per-conversation count.** The Claude apps cap a chat at 20 files. This spec caps
   a message at 20 and lets the budget and `on_demand` govern the conversation.
6. **Small CSVs.** They could go `text` under the budget instead of always `tool`.
   Left as `tool` until an arm measures it.
7. **Growth inside one turn.** Compaction acts between turns, so `document_read`
   slices can take a turn past the ceiling across tool rounds. Not addressed here.
8. ~~**Memory event retention.**~~ Answered 2026-11-10: **365 days by default,
   per deployment.** `MemoryConstruct` sets `eventExpiryDuration` to
   `min(CDK_CONVERSATION_RETENTION_DAYS, 365)`, default 365, the most AgentCore Memory
   allows (its range is 3 to 365 days). Dev's memory reads 365 (`GetMemory`, 2026-11-10).
   An event keeps the expiry it was written with. Raising the setting in 2026-10 did not
   extend events already written. So the bytes-reading restore path (`rehydrate_documents`
   for a `source.bytes` block, and `digest_for` with bytes) can go **365 days after phase
   4a reaches production**, or the deployment's own retention if lower. Until then both
   shapes restore.
