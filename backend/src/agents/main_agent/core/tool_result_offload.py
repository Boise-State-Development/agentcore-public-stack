"""
Tool-result offload at intake — the compaction escalation for oversized tool
results (docs/specs/compaction-model-relative-thresholds.md §3.6, PR-4).

The compaction cut keeps the last ``protected_turns`` turns whole. When one of
those turns carries a 90k-token tool result, the protected tail alone exceeds
the floor and no cut can get the session back under the ceiling
(``compaction_floor_unreachable``). Cutting inside the tail would drop the
turn the user is working on; the right move is to keep the *reference* and
drop the *bytes*.

Strands 1.55's vended ``ContextOffloader`` does exactly that at the cheapest
possible moment — ``AfterToolCallEvent``, before the result is appended to the
conversation. The persisted message already carries the bounded form, so a
restore reproduces it byte-for-byte and nothing in the prefix is ever
mutated after the fact (the byte-stability contract in CLAUDE.md). The model
keeps a preview and can pull any span back with ``retrieve_offloaded_content``
(pattern / line range / full).

What this module owns on top of the plugin:

- **Storage**: S3 in the user-files bucket under
  ``compaction-offload/{user_id}/{session_id}/`` — one namespaced storage per
  agent, so references are scoped to the session by construction (a session
  cannot retrieve another session's content) and a second agent instance for
  the same session (an ``@``-mention) resolves the same references.
- **No eviction from the model path.** ``evict_after_cycles=None``: the
  plugin's cycle-based eviction runs on ``BeforeModelCallEvent`` and would
  turn a retrieval into a miss mid-conversation. Objects expire by S3
  lifecycle instead (see the file-upload construct), or go with the
  conversation when the user deletes it
  (``apis/shared/sessions/offloaded_results.py``).
- **A cheap pre-filter.** The plugin sizes every result with
  ``model.count_tokens`` — a Bedrock CountTokens round trip per tool call.
  ``BoundedToolResultOffloader`` estimates with chars/4 first and only lets
  results near or over the gate reach the API.
- **JSON the retrieval tool can search.** ``retrieve_offloaded_content`` works
  by line, and an MCP server's JSON is one line, so every pattern returned the
  head of the payload. ``json_layout.searchable_text`` opens it up before the
  plugin stores it and takes the preview; a result that stays inline keeps the
  server's own text.
- **A reader for ``run_code``.** Retrieval finds a record; it can't count,
  filter or join. ``read_offloaded_result`` hands the stored bytes to the
  sandbox, and the preview says so when the agent has ``run_code``
  (docs/specs/skill-code-sandbox.md §13). It lives here because the key and
  the framing are the plugin's private details.
- **A content-free record per offload** (``AgentCoreStack/Compaction``:
  ``ToolResultOffloaded`` + token count), so the data point "how much tool
  payload were we about to put in the prefix" exists.

Documents attached by the user are NOT handled here: the digest + page-range
read tool in ``document-context-offload.md`` is the right shape for those, and
this module deliberately does not strip them.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional, Tuple

from agents.main_agent.config.constants import Defaults, EnvVars
from agents.main_agent.core.json_layout import searchable_text
from agents.main_agent.session.compaction_policy import estimate_message_tokens
from apis.shared.sessions.offloaded_results import offload_prefix

logger = logging.getLogger(__name__)

# Below this fraction of the gate the chars/4 estimate is trusted outright
# and CountTokens is skipped. The heuristic is ~±25% on English text and JSON;
# half the gate leaves that margin twice over.
PREFILTER_RATIO = 0.5

# Tools whose results are never offloaded. Each one's bound is something other
# than an external payload, and a preview in place of the result would defeat
# the call.
#
# - ``document_read`` returns the page slice the model just asked for as a
#   native document block; offloading it to S3 and handing back a text preview
#   would undo the read and cost a second round trip
#   (docs/specs/document-context-offload.md §4B). Its own ``max_pages`` cap is
#   the bound.
# - ``skills`` is the vended Strands ``AgentSkills`` activation tool: its result
#   is the skill's SKILL.md body, instructions the model must follow verbatim.
#   A preview plus a retrieval handle quietly degrades skill-following: nothing
#   makes the model pull the rest before it acts on the head.
#   The skill author bounds its size; no external payload does.
# - ``project_files`` / ``knowledge_files`` (one tool, two voices, in
#   ``builtin_tools/project_files_tool.py``) read a knowledge-base file the
#   model named, one ``WORKSPACE_READ_MAX_BYTES`` (48 KB) page per call,
#   continued with ``offset``: the tool already pages, so offloading a page
#   pages it twice. A full page measured 9,149 tokens on Haiku 4.5
#   (CountTokens, 2026-11-08). Offloaded, the result was worse than a preview:
#   it is a ``json`` block, which the plugin stores as one ``json.dumps`` line
#   with the file's newlines escaped, so line-pattern retrieval returned only
#   the head of that line and the model could not reach a section past the
#   preview (eval case ``project_kb.large_read_file_by_name``). A listing is
#   bounded at 100 entries, under the gate either way.
#
# ``read_skill_file`` is NOT here outright: reference files run up to 1 MiB
# of arbitrary text (schemas, data, inert scripts), which is exactly the
# payload a preview plus pattern/line-range retrieval exists for. It gets a
# higher gate of its own instead (``SKILL_FILE_INLINE_TOOLS``).
OFFLOAD_EXEMPT_TOOLS = frozenset({"document_read", "skills", "project_files", "knowledge_files"})

# Tools whose results stay inline up to ``SKILL_FILE_INLINE_MAX_TOKENS``
# rather than the ordinary gate. ``read_skill_file`` returns a reference the
# skill's own instructions told the model to read, most often the rest of the
# instructions (a process file, a playbook), and those have to be read whole:
# a dev contract-redline run read a 9k-token process file and a 12k-token
# playbook, got a 1k preview of each, and called ``retrieve_offloaded_content``
# for both at once. Offloading such a file buys nothing (the full text reaches
# the prompt anyway) and costs a round trip plus the preview, kept in history
# beside the full text. The bound keeps a genuinely large reference offloaded.
SKILL_FILE_INLINE_TOOLS = frozenset({"read_skill_file"})

# The tool that can open a stored result, and the line the preview gains when
# the agent has it. The path is in the line because the model writes the code
# that opens the file in the same call that names it.
RUN_CODE_TOOL = "run_code"
RUN_CODE_HINT = (
    "To count, filter or join the whole result, pass a reference in run_code's `files`: "
    "it is copied to inputs/<reference>.json, or .txt if it is not JSON."
)

# Longer than any provider's tool-use id; S3 refuses a key past 1,024 bytes.
MAX_REFERENCE_CHARS = 512


def tool_result_offload_enabled() -> bool:
    """Default ON with a kill switch (house style): only the literal "false" disables."""
    return os.environ.get(EnvVars.TOOL_RESULT_OFFLOAD_ENABLED, "").strip().lower() != "false"


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _import_plugin():
    from strands.vended_plugins.context_offloader import ContextOffloader

    return ContextOffloader


def _exempt_tool(event: Any) -> bool:
    """True when the event's tool is in ``OFFLOAD_EXEMPT_TOOLS``."""
    try:
        name = (getattr(event, "tool_use", None) or {}).get("name")
    except Exception:  # noqa: BLE001
        return False
    return name in OFFLOAD_EXEMPT_TOOLS


def _skill_file_inline_max_tokens() -> int:
    return max(0, _int_env(EnvVars.SKILL_FILE_INLINE_MAX_TOKENS, Defaults.SKILL_FILE_INLINE_MAX_TOKENS))


def _tool_name(event: Any) -> Optional[str]:
    try:
        return (getattr(event, "tool_use", None) or {}).get("name")
    except Exception:  # noqa: BLE001
        return None


def _should_offload(tool_name: str, _token_count: int) -> bool:
    """The plugin's own ``should_offload`` hook — defense in depth behind the
    mixin's early return, for the path where the base class is reached."""
    return tool_name not in OFFLOAD_EXEMPT_TOOLS


def _searchable_result(result: dict) -> dict:
    """``result`` with its long one-line JSON opened up; the same object when nothing changes."""
    content = [
        {**block, "text": searchable_text(block["text"])}
        if isinstance(block, dict) and isinstance(block.get("text"), str)
        else block
        for block in result["content"]
    ]
    return {**result, "content": content} if content != result["content"] else result


def _with_run_code_hint(event: Any, source: dict) -> dict:
    """The offloaded result, saying ``run_code`` can open it when this agent has that tool.

    Goes on the message once, at intake, so a restore reproduces it. Last in
    the preview, so it does not depend on the plugin's wording. ``source`` is
    the result before the offload: one with no text or JSON has nothing to count.
    """
    result = event.result
    registry = getattr(getattr(event.agent, "tool_registry", None), "registry", None) or {}
    if RUN_CODE_TOOL not in registry or not any("text" in b or "json" in b for b in source["content"]):
        return result
    first, *rest = result["content"]
    return {**result, "content": [{**first, "text": f"{first['text']}\n{RUN_CODE_HINT}"}, *rest]}


class _OffloaderMixin:
    """Behavior layered on the vended plugin; kept separate so it can be tested
    against a stub base class without importing the real one."""

    async def _handle_tool_result(self, event: Any) -> None:  # type: ignore[override]
        try:
            result = getattr(event, "result", None)
            if not isinstance(result, dict):
                return
            content = result.get("content")
            if not isinstance(content, list):
                return
            if _exempt_tool(event):
                return
            # Cheap pre-filter: skip the CountTokens round trip for results
            # that cannot be anywhere near the gate.
            estimate = estimate_message_tokens({"role": "user", "content": [{"toolResult": result}]})
            if estimate < self._max_result_tokens * PREFILTER_RATIO:  # type: ignore[attr-defined]
                return
            # A skill file under its own bound stays inline. Judged on the
            # estimate: the bound is a size class, so the heuristic's ±25%
            # does not matter, and it spares the CountTokens call.
            if _tool_name(event) in SKILL_FILE_INLINE_TOOLS and estimate <= _skill_file_inline_max_tokens():
                return
            before = event.result
            # Off the event loop: a multi-megabyte payload takes a while to parse.
            searchable = await asyncio.to_thread(_searchable_result, result)
            event.result = searchable
            try:
                await super()._handle_tool_result(event)  # type: ignore[misc]
            finally:
                # Under the gate, or storage failed: the model gets the original.
                if event.result is searchable:
                    event.result = before
            if event.result is not before:
                event.result = _with_run_code_hint(event, before)
                self._record_offload(event, estimate)
        except Exception:  # noqa: BLE001 - offload is never worth a failed tool call
            logger.warning("tool-result offload skipped, keeping the original result", exc_info=True)

    @staticmethod
    def _record_offload(event: Any, estimate: int) -> None:
        tool_name = None
        try:
            tool_name = (getattr(event, "tool_use", None) or {}).get("name")
        except Exception:  # noqa: BLE001
            pass
        logger.info("tool_result_offloaded: tool=%s est_tokens=%d", tool_name, estimate)
        try:
            from apis.shared.observability.prompt_cache import prompt_cache_observability_enabled
            from apis.shared.observability.emf import emit_emf_metrics

            if prompt_cache_observability_enabled():
                emit_emf_metrics(
                    "AgentCoreStack/Compaction",
                    metrics={"ToolResultOffloaded": 1, "ToolResultOffloadedTokens": int(estimate)},
                    properties={"toolName": tool_name},
                    units={"ToolResultOffloadedTokens": "Count"},
                )
        except Exception as e:  # noqa: BLE001
            logger.debug("offload EMF skipped: %s", e)


def _offloader_class():
    """``BoundedToolResultOffloader`` built lazily so importing this module never
    imports the plugin (and boto3) on paths that do not use it."""
    ContextOffloader = _import_plugin()

    class BoundedToolResultOffloader(_OffloaderMixin, ContextOffloader):  # type: ignore[misc, valid-type]
        pass

    # How our override gets called. Since strands-agents 1.63.0 the base no
    # longer marks ``_handle_tool_result`` with ``@hook``; ``init_agent``
    # registers ``self._handle_tool_result`` explicitly
    # (``agent.add_hook(..., AfterToolCallEvent, order=70)``), and the bound
    # method resolves through the MRO to the mixin's override. Nothing to copy.
    #
    # Through 1.62 it was discovered instead, and an override without the
    # ``_hook_event_types`` marker shadowed the base's decorated method by name
    # and was silently never registered: the plugin loaded, published
    # ``retrieve_offloaded_content``, and offloaded nothing, which is how a
    # 107k-token tool result reached the prompt in prod with the offloader
    # enabled. The marker is now absent on purpose: on top of the explicit
    # registration it would run the callback twice. ``TestHookRegistration``
    # pins exactly one registration against the pinned Strands, so a bump that
    # moves the callback back to discovery fails CI instead of offloading
    # nothing.

    BoundedToolResultOffloader.__name__ = "BoundedToolResultOffloader"
    return BoundedToolResultOffloader


def _s3_storage(user_id: str, session_id: str, region: Optional[str] = None) -> Optional[Any]:
    """The conversation's own storage, or ``None`` when no bucket is configured."""
    bucket = os.environ.get("S3_USER_FILES_BUCKET_NAME", "").strip()
    if not bucket:
        return None
    from strands.storage import S3Storage

    return S3Storage(
        bucket,
        prefix=offload_prefix(user_id, session_id),
        region_name=region or os.environ.get("AWS_REGION", "us-west-2"),
    )


async def read_offloaded_result(
    user_id: str, session_id: str, reference: str, *, storage: Any = None
) -> Optional[Tuple[bytes, str]]:
    """``(bytes, content type)`` of a stored tool result, or ``None`` when there is none.

    ``user_id`` and ``session_id`` must come from the caller's own context,
    never from the model: they are what scopes the read. ``reference`` is the
    model's, so one that could leave the conversation's prefix is refused.
    Works with the offloader switched off, for results stored before.
    Raises when storage fails for any reason but a missing object.
    """
    if not reference or len(reference) > MAX_REFERENCE_CHARS or any(part in reference for part in ("/", "\\", "..")):
        return None
    if storage is None:
        storage = _s3_storage(user_id, session_id)
    if storage is None:
        return None
    from strands.vended_plugins.context_offloader.plugin import _retrieve_content

    try:
        return await _retrieve_content(_import_plugin()._resolve_storage(storage), reference)
    except KeyError:
        return None


def build_tool_result_offloader(
    *,
    session_id: str,
    user_id: str,
    region: Optional[str] = None,
    storage: Any = None,
) -> Optional[Any]:
    """The plugin for one agent, or ``None`` when off or unconfigured (fail-open).

    ``storage`` overrides the S3 backend (tests). Returns ``None`` — never
    raises — when the flag is off, the user-files bucket is not configured,
    or the plugin cannot be constructed.
    """
    if not tool_result_offload_enabled():
        return None
    try:
        max_tokens = max(1, _int_env(EnvVars.TOOL_RESULT_OFFLOAD_MAX_TOKENS, Defaults.TOOL_RESULT_OFFLOAD_MAX_TOKENS))
        preview = _int_env(EnvVars.TOOL_RESULT_OFFLOAD_PREVIEW_TOKENS, Defaults.TOOL_RESULT_OFFLOAD_PREVIEW_TOKENS)
        preview = max(0, min(preview, max_tokens - 1))

        if storage is None:
            storage = _s3_storage(user_id, session_id, region)
            if storage is None:
                logger.info("tool-result offload disabled: S3_USER_FILES_BUCKET_NAME is not set")
                return None

        cls = _offloader_class()
        return cls(
            storage=storage,
            max_result_tokens=max_tokens,
            preview_tokens=preview,
            include_retrieval_tool=True,
            should_offload=_should_offload,
            evict_after_cycles=None,
        )
    except Exception:  # noqa: BLE001
        logger.warning("tool-result offload disabled: plugin construction failed", exc_info=True)
        return None
