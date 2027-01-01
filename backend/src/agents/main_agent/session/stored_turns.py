"""The summarized turns, kept as text the model can search (docs/specs/idle-return-trim.md §4.1).

A compaction summary loses details. When a cut is decided, the turns it retires
are rendered as plain text and stored beside the session's offloaded tool
results, and one line after the summary names the copy. The model searches it
with ``retrieve_offloaded_content``, which every chat agent already has, so
``toolConfig`` does not change.

- **Complete.** Each cut's copy starts at the first turn, so one reference is
  enough whatever was cut before.
- **From stored history, never the live list.** A restore after a pause
  shortens old tool results in the live list; the stored ones are whole. Turns
  the user rewound are left out, and when the session row that says which those
  are cannot be read, nothing is stored.
- **Immutable.** The key carries a hash of the text, so a later cut, or another
  agent on the session, never changes what an earlier summary points at.
- **Deleted and forked with the conversation**, like every object under the
  prefix (``apis/shared/sessions/offloaded_results.py``).

Gated by ``IDLE_RETURN_TRIM_ENABLED``. Runs after the turn's last model call.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any, Dict, List, Optional, Sequence

from apis.shared.aws_clients import shared_boto_session
from apis.shared.sessions.offloaded_results import offload_prefix

logger = logging.getLogger(__name__)

#: Every stored copy's reference starts with this. Tool results are named after
#: their ``toolUseId``, which no provider starts this way.
TURNS_REFERENCE_PREFIX = "turns-"

LOOKUP_TOOL_NAME = "retrieve_offloaded_content"

#: The namespace Strands' ``ContextOffloader`` adds under the prefix it is given.
#: ``test_stored_turns`` reads a copy back through the real plugin to pin it.
_OFFLOADER_NAMESPACE = "offloader"

#: Longest line written. The lookup tool returns whole lines and cuts its answer
#: at a size, so a match deep in one very long line would be cut off unseen.
_MAX_LINE_CHARS = 500


def _wrap(line: str) -> List[str]:
    """``line`` in pieces of at most ``_MAX_LINE_CHARS``, broken at a space where there is one."""
    pieces: List[str] = []
    while len(line) > _MAX_LINE_CHARS:
        cut = line.rfind(" ", 1, _MAX_LINE_CHARS + 1)
        if cut <= 0:
            cut = _MAX_LINE_CHARS
        pieces.append(line[:cut])
        line = line[cut:].lstrip(" ")
    pieces.append(line)
    return pieces


def _as_json(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _attachment(block: Dict[str, Any]) -> Optional[str]:
    for kind in ("image", "document", "video"):
        media = block.get(kind)
        if isinstance(media, dict):
            return f"[{kind}: {media.get('name') or media.get('format') or 'attached'}]"
    return None


def _block_text(block: Any) -> Optional[str]:
    """One content block as text, or ``None`` for one that says nothing (reasoning, cache points)."""
    if not isinstance(block, dict):
        return None
    if isinstance(block.get("text"), str):
        return block["text"]
    if "json" in block:
        return _as_json(block["json"])
    tool_use = block.get("toolUse")
    if isinstance(tool_use, dict):
        return f"[called {tool_use.get('name')}]\n{_as_json(tool_use.get('input') or {})}"
    tool_result = block.get("toolResult")
    if isinstance(tool_result, dict):
        parts = [_block_text(inner) for inner in tool_result.get("content") or []]
        return "\n".join(["[tool result]", *(part for part in parts if part)])
    return _attachment(block)


def _starts_turn(message: Dict[str, Any]) -> bool:
    content = message.get("content") or []
    return message.get("role") == "user" and not any(
        isinstance(block, dict) and "toolResult" in block for block in content
    )


def render_turns(messages: Sequence[Dict[str, Any]]) -> str:
    """``messages`` as the plain text a lookup searches. Pure."""
    lines: List[str] = []
    turn = 0
    for message in messages:
        if _starts_turn(message):
            turn += 1
        parts = [_block_text(block) for block in message.get("content") or []]
        text = "\n".join(part for part in parts if part)
        if not text.strip():
            continue
        lines.append(f"[turn {turn}, {message.get('role')}]")
        for line in text.splitlines():
            lines.extend(_wrap(line))
        lines.append("")
    return "\n".join(lines)


def _frame(text: str) -> bytes:
    """The offloader's stored form: a 2-byte content-type length, the content type, the bytes."""
    content_type = b"text/plain"
    return len(content_type).to_bytes(2, "big") + content_type + text.encode("utf-8")


def stored_turns_available() -> bool:
    """Whether a copy written now could be read back: the flag, the lookup tool, and the bucket."""
    from agents.main_agent.core.tool_result_offload import tool_result_offload_enabled
    from apis.shared.feature_flags import idle_return_trim_enabled

    return idle_return_trim_enabled() and tool_result_offload_enabled() and bool(_bucket())


def _bucket() -> str:
    return os.environ.get("S3_USER_FILES_BUCKET_NAME", "").strip()


def store_turns(messages: Sequence[Dict[str, Any]], *, user_id: str, session_id: str, region: Optional[str] = None) -> Optional[str]:
    """Write ``messages`` as one searchable object and return its reference. Blocking; raises on a failed write.

    ``None`` when there is nothing to store.
    """
    text = render_turns(messages)
    if not text.strip():
        return None
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    reference = f"{TURNS_REFERENCE_PREFIX}{len(messages)}-{digest}"
    # The shared session, never boto3's default one: the caller is building a client
    # on that one at the same moment, which is not thread-safe.
    shared_boto_session().client("s3", region_name=region).put_object(
        Bucket=_bucket(),
        Key=f"{offload_prefix(user_id, session_id)}/{_OFFLOADER_NAMESPACE}/{reference}",
        Body=_frame(text),
    )
    return reference


def with_turns_pointer(summary: Optional[str], reference: Optional[str]) -> Optional[str]:
    """``summary`` with the line that names its stored turns; unchanged when there is none."""
    if not reference:
        return summary
    pointer = (
        f"The full text of the summarized turns is stored under reference `{reference}`. The summary omits details. "
        "If something said earlier in this conversation is not in view, search that reference first with "
        f"{LOOKUP_TOOL_NAME} and a pattern; other tools do not contain this conversation."
    )
    return f"{summary}\n\n{pointer}" if summary else pointer


def turns_lookup(tool_use: Any) -> Optional[Dict[str, Any]]:
    """The input of a lookup into stored turns, or ``None`` for any other tool call."""
    if not isinstance(tool_use, dict) or tool_use.get("name") != LOOKUP_TOOL_NAME:
        return None
    arguments = tool_use.get("input")
    if not isinstance(arguments, dict):
        return None
    reference = arguments.get("reference")
    if not isinstance(reference, str) or not reference.strip().startswith(TURNS_REFERENCE_PREFIX):
        return None
    return arguments


def bounded_full_read(result: Dict[str, Any], max_chars: int) -> Optional[Dict[str, Any]]:
    """A lookup that asked for everything, held to ``max_chars``; ``None`` when it already fits.

    The offloader bounds a search but returns a whole object when no pattern or
    range is given, and never offloads its own tool's results. One such call
    would put every summarized turn back into the prompt.
    """
    text = "\n".join(
        block["text"] for block in result.get("content") or []
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )
    if len(text) <= max_chars:
        return None
    cut = text.rfind("\n", 0, max_chars)
    shown = text[: cut if cut > 0 else max_chars]
    note = (
        f"[Showing lines 1 to {shown.count(chr(10)) + 1} of {text.count(chr(10)) + 1}. "
        "Search with a pattern, or pass a line_range, to read the rest.]"
    )
    return {**result, "content": [{"text": f"{shown}\n\n{note}"}]}


__all__ = [
    "LOOKUP_TOOL_NAME",
    "TURNS_REFERENCE_PREFIX",
    "bounded_full_read",
    "render_turns",
    "store_turns",
    "stored_turns_available",
    "turns_lookup",
    "with_turns_pointer",
]
