# Scoping: native citations (`searchResult` → `citationsContent`)

> Scoping note, 2026-12-13. Design only; nothing here is built. Source: Strands 1.69.0
> (#6652), pinned at `backend/pyproject.toml:77`. Origin: the Unlocks row in
> [`strands-1-69-0-readout.md`](strands-1-69-0-readout.md) (line 41).
> Line numbers are from this worktree; Strands paths are under
> `backend/.venv/lib/python3.13/site-packages/strands/`.

## Recommendation

Adopt it in slices, Web Search first, on Claude over Converse only, behind an
in-development flag. Two pieces of Strands' default behaviour must not ship as they are:

1. **The stream.** Our stream processor already forwards a Strands citation event as
   `event: citation`. That name belongs to the assistant-KB excerpt frame, which has a
   different shape. Native citations need their own event name.
2. **The history.** Strands stores a cited answer as `citationsContent` blocks in place
   of `text`. Our reload path, our readers of answer text and two of our non-Bedrock
   formatters do not handle that block. Flatten it to `text` when the message is added,
   and keep the citation metadata on a side row (`CITE#`), as `SRCV#` and `TSUM#` do.

Treat native citations as a complement to `verify_sources`, not a replacement. They
prove that a passage came from a retrieved result. They do not prove that the value the
model asserts is in that passage.

## 1. What our retrieval tools return today

| Tool | Where | Result shape | Candidate? |
|---|---|---|---|
| AgentCore Web Search (`<target>___WebSearch`) | Gateway MCP connector, `apis/shared/tools/gateway_connectors.py:46-59`. Name test at `agents/main_agent/session/hooks/web_search_defaults.py:44-46` | The connector's MCP text content: a list of results with URL, title, date and snippet. The shape is not pinned in this repo; `backend/scripts/compare_web_search.py:314-337` finds the result list by guessing keys | **First.** Each result already maps to `source` (URL), `title` and `content` (the snippet). There is no hint text to carry, which matters because Bedrock refuses a tool result that mixes `searchResult` and `text` (Strands' note at `vended_plugins/context_offloader/plugin.py:494-497`) |
| `document_read`, query mode | `apis/shared/files/document_read.py:769-794`, wrapped as `{"json": payload}` at `agents/builtin_tools/document_read_tool.py:96-101` | `results[]` of `{upload_id, filename, page?, text, truncated?}`, plus a `hint` string and a `count` | **Second.** The hits map well. The `hint` has to go, or move into a `searchResult` block, because of the no-mixing rule. Past conversations also reach the model through this path |
| Assistant / project KB retrieval | Not a tool. The route searches before the turn and pastes `[Context i]` chunks into the user message (`apis/inference_api/chat/routes.py:5504-5584`; format in `apis/shared/assistants/rag_service.py` ~797). Display cards come from `_build_citations` (`routes.py:5590-5627`), stream as `event: citation` (`routes.py:7932-7936`) and persist on the message (`routes.py:8142`) | Plain text in the user message | **Later.** `searchResult` is allowed in a user message (`types/content.py:148`), but this changes the persisted user message. Also, `_BEDROCK_CONTENT_BLOCK_KEYS` (`agents/main_agent/session/turn_based_session_manager.py:2753-2764`) has no `searchResult`, so a top-level one would be dropped on restore (`:2766-2798`). That changes history and rewrites the cache |
| `project_files` / `knowledge_files` | `agents/builtin_tools/project_files_tool.py:436-455` | Lists files or returns one whole file's text (`{"json": payload}`). It does not search | No. A whole file is a `document` case, not a search result |
| `fetch_url_content` | `agents/local_tools/url_fetcher.py:122`, result at `:265-280` | `{"json": {url, title, text_content, …}}`, up to 50,000 chars | Maybe, as one `searchResult`. But it is not a retrieval; it is one long page. Strands' offloader skips any result that contains a `searchResult` (`plugin.py:496`), so a 50k-char page would never be offloaded. Not before a size cap exists |
| Conversation search | User-facing only (`apis/shared/conversation_search/service.py`); no agent tool | — | No |

## 2. Model support, and what happens off Claude

**Claude over Converse.** `BedrockModel` sends `searchResult` on Converse
(`models/bedrock.py:1587-1597`), including inside a `toolResult`
(`:1604-1635`, which formats each item through the same function). It replays
`citationsContent` from history (`:1664-1698`) and turns a non-streamed one into
citation deltas (`:2158-2179`). Neither `model_info.json` nor our catalog says which
models accept it. The only capability keys in `model_info.json` are `acceptedMimeTypes`,
`chatCompletionsTools`, `defaultEffort`, `deferredToolLoading`, `forcedToolChoice`,
`nativeStructuredOutput`, `promptCaching`, `serverSideSummary`,
`systemPromptPlacement`, `temporaryMessages` and `toolUse`. Our Claude rows
(`frontend/ai.client/src/app/admin/manage-models/models/curated-models.ts`: Opus 5.5
`:186`, Opus 4.7 `:236`, Sonnet 5.5 `:274`, Sonnet 5 `:316` as `global.*`, Sonnet 4.6
`:346`, Haiku 5.5 `:378`, Haiku 4.5 `:441`) need a dev probe each, on both `us.*` and
`global.*`. AWS's model cards are the source to check.

**Other models.** The block reaches every provider through the stored history, so the
case to plan for is a session that switches model, or an `@`-mention turn on another
Agent.

| Provider path (agent_factory.py:288-299) | `searchResult` in a tool result | `citationsContent` in assistant history |
|---|---|---|
| Bedrock Converse, non-Claude (Nova, Ergo, Kimi on Converse) | Sent as is. Whether Bedrock refuses it is **unknown**; probe it | Sent as is; same unknown |
| `OpenAIResponsesModel` (GPT on bedrock-runtime Responses, some Mantle) | **Dropped without a word**: only `json`/`text`/`image`/`document` are handled (`models/openai_responses.py:1110-1127`), so the model gets an empty output | Flattened to text (`:1065-1066`) |
| `OpenAIModel` (Chat Completions, most Mantle) | **Dropped without a word** (`models/openai.py:306-316`) | **Raises** `TypeError` (`:259`); every later turn fails |
| `GeminiModel` | **Raises** `TypeError` in `_tool_result_media` (`models/gemini.py:63-69`, reached from `:294-301`) | **Raises** `TypeError` (`:287`) |

Silent loss is worse than a crash here: the model answers as if the search found
nothing. So a per-call projection is required. Add it beside `text_only_input` and
`no_native_pdf_input` in `AgentFactory._project_model_history`
(`agents/main_agent/core/agent_factory.py:41-91`). For any model not on a citations
allow-list it renders each `searchResult` as text ("title — source\ncontent"). It runs
per call and never writes the shared message list. Store `searchResult` only when the
turn's own model is on the list. Projecting back to text for other models covers
switches and `@`-mentions. A model switch already rewrites the cache
(`modelSwitched`), so the projection adds no unexplained miss.

## 3. The stream path today

Strands puts a citation delta in its stream state and yields a `CitationStreamEvent`
of the form `{"citation": …, "delta": …}` (`event_loop/streaming.py:249-254`;
`types/_events.py:136-141`). In our code:

- `_handle_content_block_events` ignores the raw `contentBlockDelta` with a `citation`
  delta. It emits no delta, but it does emit the block's `content_block_stop`
  (`agents/main_agent/streaming/stream_processor.py:614-640`).
- `_handle_citation_events` matches the top-level `citation` key
  (`stream_processor.py:1017-1019`, called at `:1553`) and emits
  `type: "citation"`, `data: {"citation": {...}}`.
- The coordinator forwards it unchanged as `event: citation`
  (`stream_coordinator.py:1704`, `:4238-4253`).

The stream does not crash; the event is passed through under a name that is already
taken. Today `event: citation` is the KB excerpt card
`{assistantId, documentId, fileName, text, sourceUrl?}`. It is missing from the SSE
table in CLAUDE.md, which should be fixed separately. What each client does with the
native payload:

- **SPA:** `validateCitation` requires the KB fields
  (`frontend/ai.client/src/app/shared/utils/stream-parser/stream-parser-core.ts:1152-1165`),
  so the frame is dropped without a word (`:1303-1306`). Harmless.
- **TUI:** builds a `CitationEvent` with empty fields
  (`tui/src/aps_tui/client/agent_events.py:824-830`), then shows a blank "knowledge-base
  excerpt" notice. Visible garbage.
- **iOS:** `citation` is on the ignore list (`ios/AgentCoreKit/Sources/AgentCoreKit/ChatEvents.swift:132`). Harmless.

**What's needed.** Stop forwarding Strands' `citation` and `citationsContent` keys
under `citation` (`stream_processor.py:1017-1032`). That code was written for a
`citation_start_delta` format that Strands does not emit. Add a new event,
`source_citations`, sent once per finished content block, or batched before `done`:
`{type, sessionId, messageIndex, blockIndex, citations: [{toolUseId, resultIndex,
source, title, start, end}]}`. `start`/`end` are the cited content-block indices
within that `searchResult`. It is a new name, so the TUI logs it once and iOS must skip
it, per `ios/CLAUDE.md`. Nothing that exists changes shape. A frame should carry no
quoted text (see §4). The SPA renders it under the answer the way `source_provenance`
is rendered. The text delta stream stays as it is: cited text still arrives as plain
`text` deltas.

## 4. Persistence and the prompt cache

**What Strands stores.** When a content block received any citation delta, Strands
saves the block's whole text as
`{"citationsContent": {"citations": [...], "content": [{"text": …}]}}` instead of
`{"text": …}` (`event_loop/streaming.py:371-377`). The session manager keeps it
(`citationsContent` is on the allow-list, `turn_based_session_manager.py:2754`), and
Bedrock replays all of it every turn: `location`, `sourceContent` (the quoted source
text), `title` and `source` (`models/bedrock.py:1665-1698`).

**What breaks if we keep it.**

- Reload: `_convert_content_block` has no `citationsContent` branch. It falls through
  to `text = str(content_item)` (`apis/shared/sessions/messages.py:191-195`), so after
  a reload the answer shows as a Python dict repr on all three clients.
- About 36 backend modules read answer text from `"text"` blocks: titles, export,
  tool summaries, the ledger's empty-answer count, compaction. Each one would see a
  cited answer as empty or partial.
- `OpenAIModel` and `GeminiModel` raise on it (§2).

**Recommendation: flatten when the message is added.** Add a `MessageAddedEvent` hook
that runs before the session manager's own append. It replaces each
`citationsContent` with `{"text": <concatenated content text>}`, byte for byte as the
model wrote it, and parks the citations on a broker keyed on `(user_id, session_id)`.
This is the `tool_group_summary` / `source_provenance` pattern. The coordinator drains
the broker into `source_citations` and a `CITE#<messageId>#<blockIndex>` row in
sessions-metadata, on the existing `SessionLookupIndex` GSI. `GET /messages` replays
the rows as `sourceCitations`.

This keeps the cache contract. The message is rewritten before any model call has read
it: the next call in the turn is the first to put it in a prefix. After that it is
plain text in memory, in storage and on restore, so a restore is byte-stable and
`_sanitize_restored_content_blocks` has nothing new to handle. Hook order is the one
real risk, because Strands also appends the message to `agent.messages`. Pin it with a
test that an assistant message with citations persists as `text`, and that the next
call's `historyHash` matches the hash after a restore.

**Cost, per turn** (Sonnet 5.5 `us.*`: $2.20 input, $2.75 cache write, $0.11 cache
read, $11 output per MTok; `curated-models.ts:274-290`).

- *Tool result.* Five Web Search results measure ~2,650 tokens as JSON text
  (`docs/specs/web-search-default-comparison-findings.md`): ~$0.0073 to write once,
  then ~$0.0003 per later turn. As `searchResult` blocks the JSON keys go away, so
  expect the same or fewer tokens; Bedrock's framing is unmeasured. `toolConfig` does
  not change.
- *Citations kept in history (rejected).* 8 citations × ~80 tokens (quote, title, URL)
  is ~640 tokens: ~$0.0018 once, then ~$0.00007 per turn. That is small in dollars. It
  is rejected for the breakage above, and because the cost tenet puts display-only data
  on a side row.
- *Output.* Whether Bedrock bills cited text as output is **unmeasured** (Anthropic's
  own API does not). If it does, 640 tokens is ~$0.007 per cited answer, about the
  whole tool-result write. Measure `outputTokens` on a dev A/B before slice 2.
- *Side row.* One DynamoDB write per cited message, after the first token.

**Licensing.** The search terms restrict storing results
(`web-search-default-comparison-findings.md:58`). A `CITE#` row holds URL, title and
indices only, never `sourceContent`; the SPA takes quote text from the stored tool result.

**TTFT.** The converter is an `AfterToolCallEvent` dict transform with no I/O. It
replaces `event.result` and never writes into it. The flattening hook runs after the
model answers. Neither one touches the turn-path I/O inventory.

**Size.** The offloader skips `searchResult` results (`plugin.py:496`), and compaction
only shortens `text`/`image` in tool results (`turn_based_session_manager.py:3293-3320`).
So the converter must cap result count, characters per result, and total characters.

## 5. Relationship to `verify_sources`

They complement each other; one cannot replace the other.

- `verify_sources` checks **uploaded documents**. The model names a value and a quote,
  and `source_provenance` collapses two checks into `supported` / `quote_unsupported` /
  `unassessed` / `unverified` (`apis/shared/files/source_provenance.py:57-69`,
  `verify_claim` at `:712`).
- A native citation's `sourceContent` comes from the source by construction. So it
  answers the first question (*is the passage real?*) for free. It says nothing about
  the second (*is the asserted value in it?*). The provenance spec already calls this
  the weaker claim for KB chunks: "is this in the context we gave you"
  (`docs/specs/source-provenance-verification.md:319`).

Where they could meet (open, not in the first slice):

- Run `_value_in_quote` (`source_provenance.py:645`) per cited span: the cited block's
  generated text is the claim, and the cited content blocks (`searchResultIndex`,
  `start`, `end`) are the quote. Only numbers and dates are checkable, so most prose
  reads `unassessed`, which is honest. A `quote_unsupported` would be a real signal: a
  figure in the answer that its own citation does not contain.
- A web `Locator` would need a new `kind: "result"`. Today the kinds are page, paragraph
  and line (`:74-76`).
- Native document citations (`models/bedrock.py:1538-1539`) could later locate quotes
  for `verify_sources`. They would not replace its value check.

## 6. Flag

Yes, it needs a flag. It is half-finished work that will land over several PRs. It
changes what users see in an answer, and it changes the tool-result shape for a
capability other deployments run. Per CLAUDE.md's flag rules:

- `NATIVE_CITATIONS_ENABLED`, **in development, default off** (only `"true"` enables).
- **Read by the Runtime only** (converter, flattening hook, `source_citations` drain),
  written there only while on. app-api replays `CITE#` rows with no copy, because only
  the flagged writer creates them. CDK: `CDK_NATIVE_CITATIONS_ENABLED` via `platform.yml`.
- **SPA:** `features.nativeCitations`, for rendering only. The TUI and iOS need none.
- **Kind once finished: a feature switch.** Inline source citations are a product
  choice. The projection (§2) is not gated, because it is what keeps any history that
  holds a `searchResult` working.
- Add one line to CLAUDE.md's off-by-default list and a docs-site row.

## 7. Phased plan

1. **Probe (no code merged).** On dev, send one Converse request per curated Claude id
   (`us.*` and `global.*`) and one per non-Claude Converse row (Ergo, Kimi K3.1), with
   a `searchResult` in a `toolResult`. Record which models accept it, refuse it, or
   ignore it, and the token counts (CountTokens), both against the same results sent
   as JSON text. Also pin the Web Search 1.3.0 result shape with a fixture.
2. **Slice 1: plumbing, flag on in dev only.** Add the projection (§2) and its tests per
   provider, ungated. Fix `stream_processor.py:1017-1032` so it no longer emits
   `citation` for Strands keys; that alone fixes the TUI hazard. Add the flattening
   hook, the `CITE#` row, `source_citations` and the CLAUDE.md SSE table row. No tool
   is converted yet, so on dev a cited answer can only come from a test fixture.
3. **Slice 2: Web Search → `searchResult`**, on allow-listed Claude models, behind the
   flag. Add an `AfterToolCallEvent` converter beside `WebSearchDefaultsHook`, with
   caps. The SPA renders citations under the answer. Then run the smoke pass
   (`/smoke-regression`), with rows for reload and for a model switch mid-session
   (Claude → GPT → Claude).
4. **Slice 3: `document_read` query mode**, after the hint has been moved or dropped.
5. **Slice 4 (separate decision):** KB augmentation as user-message `searchResult`.
   Add `searchResult` to the restore allow-list first.
6. **Slice 5 (optional):** the value check on cited spans (§5).

**Measure before default-on.**

- Evals: the `web_research` case in `backend/evals/cases/agent_harness.json`, flag on
  vs off. Record citation rate, judge score, and cost per model (estimate vs `calls.json`).
- Ledger (`/release-readout`) on dev with the flag on: flat `outputTokens` per
  web-search turn, no new `miss_avoidable` / `partial_miss`, `historyHash` stable across
  a restore on the `C#` rows, and a Web Search payload that is the same or smaller.
- Zero `Dropping unrecognized content block` warnings and zero `TypeError` turns on a
  session that switches model.

## Open questions

- Which Claude ids accept `searchResult` on Converse? Does a non-Claude Converse model
  refuse it, or accept it and ignore it?
- Does Bedrock bill cited text as output, or as input when it is replayed?
- What does a Web Search 1.3.0 result hold exactly? Do the search terms allow showing a
  quote in the UI?
- Inline markers or a list under the answer? Inline needs each block's character range
  recorded by the flattening hook.
- `@`-mention and handoff-brief builds reuse `AgentFactory`; confirm they get the
  projection.
