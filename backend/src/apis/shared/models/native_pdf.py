"""Keep native PDF blocks off a model that reads images but refuses PDFs.

The GPT-6.2 family on ``bedrock-runtime`` reads text and images, but refuses a
PDF in any shape: "The model 'openai.gpt-6.2-sol' does not support PDF input."
(400, ``unsupported_value``). Measured on dev 2026-12-01 with a one-page PDF as
a Responses ``input_file``, against ``us.openai.gpt-6.2-sol`` and
``us.openai.gpt-6.2-astra``; ``us.openai.gpt-6.1-sol`` read the same request.
The model card says to send documents as an ``input_file`` on Responses, so
the card is wrong about this family, and the turn force-stopped on the first
PDF attachment.

Two ways a PDF reaches the model, and each has its own guard:

- **This turn's attachments.** ``ModelFacts.native_pdf`` tells the attachment
  planner, which sends the PDF's text layer instead (or leaves it on demand
  through ``document_read`` when it is over the budget); the route extracts it
  off the event loop.
- **History.** A PDF sent natively to another model earlier in a warm session
  is still a ``document`` block in the shared message list. The projection
  below replaces it, per call, with a one-line note, the same way
  ``text_only_input`` handles a text-only model: never in place, and
  deterministic, so the projected prefix is byte-stable turn to turn.

The list is code, not a catalog field, like ``EXPLICIT_CACHE_REQUIRED_MODELS``
and ``_PDF_PAGE_LIMITS``: it is a measured fact about the endpoint, not a
choice an admin makes. Probe a new sibling before adding it.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional

from apis.shared.models.history_projection import project_model_history

#: Model families that refuse a native PDF, matched on the id after any
#: inference-profile prefix and up to a ``-`` variant (``gpt-6.2-sol``,
#: ``gpt-6.2-astra``). ``openai.gpt-6.21`` would not match.
NO_NATIVE_PDF_MODEL_FAMILIES = ("openai.gpt-6.2",)

_FAMILY_PATTERNS = tuple(
    re.compile(r"(?:^|\.)" + re.escape(family) + r"(?:-|$)") for family in NO_NATIVE_PDF_MODEL_FAMILIES
)


def reads_native_pdf(model_id: Optional[str]) -> bool:
    """Whether ``model_id`` accepts a PDF as a native document block.

    ``True`` for every model not in :data:`NO_NATIVE_PDF_MODEL_FAMILIES`, and
    for no id at all: the default turn path is unchanged.
    """
    mid = (model_id or "").strip().lower()
    return not any(pattern.search(mid) for pattern in _FAMILY_PATTERNS)


def _is_pdf(document: Any) -> bool:
    return isinstance(document, dict) and str(document.get("format") or "").strip().lower() == "pdf"


def _placeholder(document: Any) -> str:
    """The text that stands in for one PDF block. Pure: same block, same text."""
    name = document.get("name") if isinstance(document, dict) else None
    label = f'PDF "{name.strip()}"' if isinstance(name, str) and name.strip() else "A PDF"
    return (
        f"[{label} is not shown: the current model cannot read PDF files. "
        "Read its text with document_read when that tool is available.]"
    )


def _project_block(block: Any) -> Any:
    if not isinstance(block, dict):
        return block
    if "document" in block:
        return {"text": _placeholder(block["document"])} if _is_pdf(block["document"]) else block
    tool_result = block.get("toolResult")
    if not isinstance(tool_result, dict):
        return block
    items = tool_result.get("content")
    if not isinstance(items, list):
        return block
    projected = _project_content(items)
    if projected is items:
        return block
    return {**block, "toolResult": {**tool_result, "content": projected}}


def _project_content(content: List[Any]) -> List[Any]:
    replaced: Optional[List[Any]] = None
    for i, block in enumerate(content):
        projected = _project_block(block)
        if projected is not block:
            if replaced is None:
                replaced = list(content)
            replaced[i] = projected
    return content if replaced is None else replaced


def project_pdf_free_messages(messages: List[Any]) -> List[Any]:
    """``messages`` with every PDF document block replaced by a one-line note.

    Returns ``messages`` itself when there is no PDF to replace. Otherwise a
    new list that shares every untouched message with the input. Images and
    non-PDF documents are left alone.
    """
    replaced: Optional[List[Any]] = None
    for i, message in enumerate(messages):
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        projected = _project_content(content)
        if projected is not content:
            if replaced is None:
                replaced = list(messages)
            replaced[i] = {**message, "content": projected}
    return messages if replaced is None else replaced


def no_native_pdf_input(model: Any) -> Any:
    """Make ``model`` see its message history with PDF blocks replaced by notes."""
    return project_model_history(model, project_pdf_free_messages)
