"""``document_read`` — page-range and pattern retrieval over the session's documents.

The recovery half of ``docs/specs/document-context-offload.md`` (§4B). A
document the user attached lives in the model's context only until history
is restored (restore strips inline bytes; see
``TurnBasedSessionManager._strip_document_bytes``) or, later, until the
offload trigger swaps it for a digest. This tool is how the model gets the
part it needs back — a PDF page range as a native ``document`` block (full
fidelity: text layer plus page images), a regex over the text layer to find
the right pages, or bounded text for text-family documents.

Design notes
------------
* **Gated on session state, not on the tool picker.** The tool is built for
  any session that has a readable document (``_build_document_tools`` in
  ``apis/inference_api/chat/routes.py``), whatever the user's RBAC grants.
  The ``workspace_files`` catalog key is granted to no prod role, so gating
  there would ship the recovery path dark. Its id therefore stays OUT of
  ``INJECTED_TOOL_IDS`` — same reasoning as the Memory-Space tools: the
  governing capability is the user's own attachment.
* Identity is captured by closure (``make_document_read_tool``), never read
  from ``invocation_state``.
* One call can never re-inject a whole document: page ranges are capped by
  ``max_pages`` (default 8, hard cap 20), pattern results by match count,
  text by the workspace read bound.
* A pattern scan is bounded in *time* as well as in output. The regex is
  model-supplied, and a nested-quantifier pattern makes Python's backtracking
  engine run exponentially — measured at 14 s for a 28-character line, against
  extracted PDF lines of 60–100 — with no way to cancel a running
  ``re.search``. ``catastrophic_pattern`` refuses that family up front (the
  pattern is searched literally, and the payload says so) and
  ``DOCUMENT_READ_PATTERN_BUDGET_SECONDS`` bounds the walk for anything it
  does not catch.
* **Content-free record per call** in ``AgentCoreStack/Compaction``
  (``DocumentRead``, ``DocumentReadPages``, ``DocumentReadBytes``; properties
  ``mode`` / ``format``) — the same namespace as the compaction cut and
  tool-result offload records, so one dashboard explains what bounded a
  session's prefix. Nothing from the document is ever emitted.
* Tool results carrying a native ``document`` block are exempt from the
  tool-result offloader (``core/tool_result_offload.py``): offloading the
  slice the model just asked for would defeat the read.
* **A round's page reads share one byte budget**
  (``DOCUMENT_READ_MAX_BATCH_BYTES``, 7.0 MB raw). Strands writes every
  result of a tool round into one user message, which is one AgentCore
  Memory event; past the event quota ``CreateEvent`` returns 413 and the
  turn is force-stopped. Parallel calls take their share in turn under a
  per-round lock (``_PageReadBudget``), each slicing to what is left, so a
  round's PDFs can never add up past it. The lock serializes a round's page
  reads, which costs little: PDFium is already serialized process-wide.
* **Images** come back whole, as their stored compact copy, when the model
  names one by ``upload_id`` (``read_image``), and the listing names them. It
  is how an image in a turn compaction summarized is seen again; the other
  modes do not apply to one. An image read takes its share of the round's
  byte budget like a page read.
* **Search mode** (``query``; ``docs/specs/large-document-attachments.md``
  §4F) exists only on a deployment with the attachments KB
  (``ATTACHMENT_KB_ENABLED`` on the Runtime), so the spec is constant per
  deployment. ``Retrieve`` runs only when the model asks (p50 ~670 ms), never
  ahead of the first token. Its record adds ``mode=query`` and ``hit_count``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional, Sequence, Tuple

from strands import tool
from strands.types.tools import ToolContext

from apis.shared.files.document_read import (
    DOCUMENT_READ_HARD_MAX_PAGES,
    DOCUMENT_READ_MAX_BATCH_BYTES,
    DOCUMENT_READ_MAX_PAGES,
    DocumentReadResult,
    list_session_documents,
    read_document,
    search_documents,
)
from apis.shared.files.workspace import WorkspaceError, WorkspaceStorageNotConfiguredError

logger = logging.getLogger(__name__)

#: The tool's name — also the census / ledger key and the offloader exemption.
DOCUMENT_READ_TOOL_NAME = "document_read"

_NO_STORAGE_MESSAGE = (
    "❌ Document storage is not configured (S3_USER_FILES_BUCKET_NAME is not set on the runtime)."
)


def _error(text: str) -> Dict[str, Any]:
    return {"content": [{"text": text}], "status": "error"}


def _success(result: DocumentReadResult) -> Dict[str, Any]:
    content = [{"json": result.payload}]
    if result.document_block is not None:
        content.append(result.document_block)
    content.extend(result.extra_blocks)
    return {"content": content, "status": "success"}


def _byte_budget_outcome(result: DocumentReadResult) -> Optional[str]:
    """``"trimmed"`` or ``"text"`` when the round's byte budget shaped this read."""
    if result.payload.get("page_images_omitted") == "byte_budget":
        return "text"
    if result.payload.get("truncated_to_byte_budget"):
        return "trimmed"
    return None


def record_document_read(result: DocumentReadResult) -> None:
    """One content-free EMF record per successful read. Never raises."""
    budget = _byte_budget_outcome(result)
    logger.info(
        "document_read: mode=%s format=%s pages=%d bytes=%d hits=%d%s",
        result.mode, result.format, result.pages_returned, result.bytes_returned, result.hits,
        f" byte_budget={budget}" if budget else "",
    )
    try:
        from apis.shared.observability.prompt_cache import prompt_cache_observability_enabled
        from apis.shared.observability.emf import emit_emf_metrics

        if not prompt_cache_observability_enabled():
            return
        emit_emf_metrics(
            "AgentCoreStack/Compaction",
            metrics={
                "DocumentRead": 1,
                "DocumentReadPages": int(result.pages_returned),
                "DocumentReadBytes": int(result.bytes_returned),
                **({"DocumentReadByteBudgetLimited": 1} if budget else {}),
            },
            properties={
                "mode": result.mode,
                "format": result.format,
                **({"hit_count": int(result.hits)} if result.mode == "query" else {}),
                **({"byte_budget": budget} if budget else {}),
            },
            units={"DocumentReadPages": "Count", "DocumentReadBytes": "Bytes"},
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("document_read EMF skipped: %s", e)


def _round_key(tool_context: Optional[ToolContext]) -> Optional[Tuple[str, ...]]:
    """The tool round this call belongs to: the ``toolUseId``s of the
    assistant message that requested it. Strands appends that message before
    running its tools and the results only after all of them finish, so every
    call of one round sees the same last message. ``None`` when there is no
    context (a direct call), which gives the call a budget of its own."""
    if tool_context is None:
        return None
    try:
        own = tool_context.tool_use["toolUseId"]
        last = tool_context.agent.messages[-1]
        ids = tuple(
            block["toolUse"]["toolUseId"]
            for block in last.get("content", [])
            if isinstance(block, dict) and "toolUse" in block
        )
    except Exception:  # noqa: BLE001 - an unexpected shape falls back to a per-call budget
        return None
    return ids if own in ids else (own,)


class _PageReadBudget:
    """Native-PDF bytes the page reads of the current tool round have returned.

    One per tool instance (an agent's tools are bound to one session). Rounds
    run one after another, so only the current round is kept; the lock is
    created inside the running loop, on the round's first page read.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._key: Optional[Tuple[str, ...]] = None
        self._lock: Optional[asyncio.Lock] = None
        self.used = 0

    def enter(self, key: Optional[Tuple[str, ...]]) -> asyncio.Lock:
        if key is None or key != self._key or self._lock is None:
            self._key, self._lock, self.used = key, asyncio.Lock(), 0
        return self._lock

    def remaining(self) -> int:
        return max(0, self.limit - self.used)


def make_document_read_tool(
    session_id: str,
    user_id: str,
    *,
    text_only: bool = False,
    searchable: Optional[bool] = None,
    ancestor_session_ids: Sequence[str] = (),
    pdf_as_text: bool = False,
):
    """Create a ``document_read`` tool bound to the given identity.

    ``ancestor_session_ids`` is a fork's parent and root
    (``apis.shared.sessions.fork.ancestor_session_ids``): the fork's copied
    messages name documents attached there, so the listing and the ``query``
    search include this user's documents in those sessions too. It never
    changes the spec.

    ``text_only`` is for a model whose catalog row declares TEXT input only:
    page-range reads return text instead of a native document block. The
    tool's spec (name, docstring, parameters) is identical either way, so the
    flag never changes ``toolConfig``. ``pdf_as_text`` is the same for PDFs
    alone, for a model that reads images but refuses PDFs (the GPT-6.2 family);
    the spec is identical with it too.

    ``searchable`` adds the ``query`` argument (semantic search through the
    shared attachments KB, large-document spec §4F). It defaults to the
    deployment's ``ATTACHMENT_KB_ENABLED``, which is constant for a deployment and
    never depends on whether *this* session has an indexed document: the spec
    changes once, when a deployment turns the KB on, and never flaps per session
    (PR #1218). Off, the spec is byte-for-byte the one before the search mode
    existed (pinned by ``test_document_read_search.py``).
    """
    if not session_id or not user_id:
        raise ValueError("document_read requires a session_id and a user_id")
    if searchable is None:
        from apis.shared.feature_flags import attachment_kb_enabled

        searchable = attachment_kb_enabled()

    budget = _PageReadBudget(DOCUMENT_READ_MAX_BATCH_BYTES)

    async def _read(upload_id: str, page_range: str, pattern: str, max_pages: int, offset: int,
                    tool_context: Optional[ToolContext]) -> DocumentReadResult:
        kwargs = dict(
            page_range=page_range or None,
            pattern=pattern or None,
            max_pages=max_pages,
            offset=offset,
            text_only=text_only,
            pdf_as_text=pdf_as_text,
        )
        # A page range (a native PDF) or a bare upload id (which may be an
        # image, returned whole) can return bytes, so only they take a share.
        if pattern or text_only or budget.limit <= 0:
            return await read_document(user_id, session_id, upload_id, **kwargs)
        async with budget.enter(_round_key(tool_context)):
            result = await read_document(
                user_id, session_id, upload_id, max_document_bytes=max(1, budget.remaining()), **kwargs
            )
            if result.document_block is not None or result.mode == "image":
                budget.used += result.bytes_returned
            return result

    async def _run(
        upload_id: str,
        page_range: str,
        pattern: str,
        query: str,
        max_pages: int,
        offset: int,
        tool_context: Optional[ToolContext] = None,
    ) -> Any:
        try:
            if query and query.strip():
                result = await search_documents(
                    user_id,
                    session_id,
                    query,
                    upload_id=upload_id or None,
                    kb_enabled=searchable,
                    ancestor_session_ids=ancestor_session_ids,
                )
            elif not upload_id:
                listing = await list_session_documents(
                    user_id, session_id, ancestor_session_ids=ancestor_session_ids, include_images=True
                )
                listing["hint"] = (
                    "Call again with upload_id plus page_range (PDF), pattern, or neither."
                    + (" An image's upload_id alone returns the image." if listing.get("images") else "")
                )
                result = DocumentReadResult(mode="list", payload=listing)
            else:
                result = await _read(upload_id, page_range, pattern, max_pages, offset, tool_context)
        except WorkspaceStorageNotConfiguredError:
            return _error(_NO_STORAGE_MESSAGE)
        except WorkspaceError as exc:
            return _error(f"❌ {exc}")
        except Exception as exc:  # noqa: BLE001 - surface conversationally, never raise through the loop
            logger.error("document_read error: %s", exc, exc_info=True)
            return _error(f"❌ Failed to read document '{upload_id}': {exc}")

        record_document_read(result)
        return _success(result)

    if searchable:
        return _make_searchable_tool(_run)

    @tool(name=DOCUMENT_READ_TOOL_NAME, context=True)
    async def document_read(
        upload_id: str = "",
        page_range: str = "",
        pattern: str = "",
        max_pages: int = DOCUMENT_READ_MAX_PAGES,
        offset: int = 0,
        tool_context: Optional[ToolContext] = None,
    ) -> Any:
        """Read part of a document the user attached to this conversation.

        Use this when a document or image you need is no longer inline (its
        content was replaced by a placeholder, a digest or a summary of
        earlier turns) or when you need specific pages of a long document.

        Modes, by argument:
        - No arguments: list this conversation's readable documents and its
          images with their upload_id, format and size.
        - An image's upload_id alone: returns that image, to look at again.
        - upload_id + page_range (PDF only, e.g. "4-7"): returns those pages
          as an attached document at full fidelity (text and page images),
          at most max_pages per call. The attachment's own page k is
          original page start+k-1 — cite original page numbers.
        - upload_id + pattern: case-insensitive regex over the text; returns
          matching lines with page numbers (PDF) or line/paragraph numbers
          (text, Word), so you can then read the right pages. Use this first
          on a long document instead of paging through it.
        - upload_id alone: for a PDF, the page count and a per-page snippet
          index; for text and Word documents, the text itself (bounded —
          continue with offset = next_offset when truncated).

        Prefer pattern then a narrow page_range over reading many pages.
        Spreadsheets are read with analyze_spreadsheet and presentations
        with read_powerpoint_presentation, not here.

        Args:
            upload_id: The document's id (from the listing, the attachment
                note, or an earlier call). Empty to list documents.
            page_range: 1-indexed inclusive page range for PDFs, "start-end"
                or a single page "5".
            pattern: Regular expression (case-insensitive) to search for.
                Do not nest one unbounded quantifier inside another — write
                "X+" rather than "(X+)+" — because such a pattern can take
                exponential time; it is searched as literal text instead and
                the result says so.
            max_pages: Cap on pages returned by page_range (default 8, hard
                cap 20).
            offset: Byte offset to continue a truncated text read.

        Returns:
            JSON metadata, plus the requested pages as an attached document
            for page_range reads, or the image for an image.
        """
        return await _run(upload_id, page_range, pattern, "", max_pages, offset, tool_context)

    return document_read


def _make_searchable_tool(run):
    """``document_read`` with the ``query`` argument, for a deployment with the KB.

    A separate function rather than a docstring edited at runtime: Strands builds
    the spec from the signature and docstring at decoration time, and the
    non-searchable spec must stay exactly as it was.
    """

    @tool(name=DOCUMENT_READ_TOOL_NAME, context=True)
    async def document_read(
        upload_id: str = "",
        page_range: str = "",
        pattern: str = "",
        query: str = "",
        max_pages: int = DOCUMENT_READ_MAX_PAGES,
        offset: int = 0,
        tool_context: Optional[ToolContext] = None,
    ) -> Any:
        """Read part of a document the user attached to this conversation.

        Use this when a document or image you need is no longer inline (its
        content was replaced by a placeholder, a digest or a summary of
        earlier turns) or when you need specific pages of a long document.

        Modes, by argument:
        - No arguments: list this conversation's readable documents and its
          images with their upload_id, format and size.
        - An image's upload_id alone: returns that image, to look at again.
        - upload_id + page_range (PDF only, e.g. "4-7"): returns those pages
          as an attached document at full fidelity (text and page images),
          at most max_pages per call. The attachment's own page k is
          original page start+k-1 — cite original page numbers.
        - upload_id + pattern: case-insensitive regex over the text; returns
          matching lines with page numbers (PDF) or line/paragraph numbers
          (text, Word), so you can then read the right pages. Use this first
          on a long document instead of paging through it.
        - query (optionally with upload_id): semantic search over this
          conversation's large documents, or just that one; returns the best
          matching excerpts with their PDF page numbers. Use it when you know
          what you are looking for but not the exact words, and for scanned
          or layout-heavy documents whose text a pattern cannot match. Then
          read the pages it names with page_range before answering. A
          document not yet indexed is reported as such: use pattern instead.
        - upload_id alone: for a PDF, the page count and a per-page snippet
          index; for text and Word documents, the text itself (bounded —
          continue with offset = next_offset when truncated).

        Prefer pattern or query, then a narrow page_range, over reading many
        pages. Spreadsheets are read with analyze_spreadsheet and presentations
        with read_powerpoint_presentation, not here.

        Args:
            upload_id: The document's id (from the listing, the attachment
                note, or an earlier call). Empty to list documents, or with
                query to search every large document in the conversation.
            page_range: 1-indexed inclusive page range for PDFs, "start-end"
                or a single page "5".
            pattern: Regular expression (case-insensitive) to search for.
                Do not nest one unbounded quantifier inside another — write
                "X+" rather than "(X+)+" — because such a pattern can take
                exponential time; it is searched as literal text instead and
                the result says so.
            query: Natural-language search over large documents. When set,
                page_range and pattern are ignored.
            max_pages: Cap on pages returned by page_range (default 8, hard
                cap 20).
            offset: Byte offset to continue a truncated text read.

        Returns:
            JSON metadata, plus the requested pages as an attached document
            for page_range reads, or the image for an image.
        """
        return await run(upload_id, page_range, pattern, query, max_pages, offset, tool_context)

    return document_read


__all__ = [
    "DOCUMENT_READ_HARD_MAX_PAGES",
    "DOCUMENT_READ_MAX_PAGES",
    "DOCUMENT_READ_TOOL_NAME",
    "make_document_read_tool",
    "record_document_read",
]
