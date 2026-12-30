"""Messages service layer

Retrieves conversation history from AgentCore Memory, falling back to the
conversation archive (text only) for a session whose Memory events expired.
"""

import base64
import logging
import os
from typing import Any, Dict, List, Optional, Tuple, TypeVar

from apis.shared.aws_clients import shared_boto_session
from apis.shared.files.attachment_handle import handle_of, strip_handles_for_display
from apis.shared.models.assistant_prefill import is_continuation_prompt

# Relative imports from shared sessions module
from .memory_reads import checked_read
from .models import Message, MessageContent, MessageResponse, MessagesListResponse, MessageMetadata, Citation

logger = logging.getLogger(__name__)


# Check if AgentCore Memory is available
try:
    from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig, PersistenceMode
    from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager

    AGENTCORE_MEMORY_AVAILABLE = True
except ImportError:
    AGENTCORE_MEMORY_AVAILABLE = False
    logger.warning("AgentCore Memory not available - install bedrock_agentcore package")


def _ensure_image_base64(image_data: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure image data has base64 encoding instead of raw bytes

    Handles image content from tool results where bytes may be raw.
    Converts to base64 string for JSON serialization.
    """
    if not image_data:
        return image_data

    # A handle in place of the bytes (unified-attachment-delivery §6.2). No
    # client renders a user message's image from these bytes (the web app
    # shows the upload's own preview), so the format is all that is returned.
    if handle_of(image_data) is not None:
        return {"format": image_data.get("format", "png")}

    # Check for source.bytes pattern (from Code Interpreter tool)
    source = image_data.get("source", {})
    if isinstance(source, dict) and "bytes" in source:
        raw_bytes = source["bytes"]
        if isinstance(raw_bytes, bytes):
            # Convert raw bytes to base64 string
            encoded = base64.b64encode(raw_bytes).decode("utf-8")
            return {"format": image_data.get("format", "png"), "data": encoded}
        elif isinstance(raw_bytes, str):
            # Already a string (possibly base64), use as-is
            return {"format": image_data.get("format", "png"), "data": raw_bytes}

    # Check if already in frontend format (format + data)
    if "data" in image_data and "format" in image_data:
        return image_data

    return image_data


def _ensure_document_base64(document_data: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure document data has base64 encoding instead of raw bytes

    Handles document content where bytes may be raw (from multimodal input).
    Converts to base64 string for JSON serialization.

    Document structure from PromptBuilder:
    {
        "format": "pdf",
        "name": "filename.pdf",
        "source": {
            "bytes": <raw bytes>
        }
    }

    Converted to frontend format:
    {
        "format": "pdf",
        "name": "filename.pdf",
        "data": "<base64 string>"
    }
    """
    if not document_data:
        return document_data

    # A handle in place of the bytes (unified-attachment-delivery §6.2): the
    # name and format, which is all a client reads.
    if handle_of(document_data) is not None:
        return strip_handles_for_display(document_data)

    # Check for source.bytes pattern (from multimodal document input)
    source = document_data.get("source", {})
    if isinstance(source, dict) and "bytes" in source:
        raw_bytes = source["bytes"]
        if isinstance(raw_bytes, bytes):
            # Convert raw bytes to base64 string
            encoded = base64.b64encode(raw_bytes).decode("utf-8")
            return {"format": document_data.get("format", "txt"), "name": document_data.get("name", "document"), "data": encoded}
        elif isinstance(raw_bytes, str):
            # Already a string (possibly base64), use as-is
            return {"format": document_data.get("format", "txt"), "name": document_data.get("name", "document"), "data": raw_bytes}

    # Check if already in frontend format (format + name + data)
    if "data" in document_data and "format" in document_data:
        return document_data

    return document_data


def _process_tool_result_content(tool_result: Dict[str, Any]) -> Dict[str, Any]:
    """Process tool result content to ensure binary data is base64 encoded

    Tool results can contain nested image or document content that needs conversion.
    """
    if not tool_result:
        return tool_result

    content = tool_result.get("content", [])
    if not isinstance(content, list):
        return tool_result

    processed_content = []
    for item in content:
        if isinstance(item, dict):
            processed_item = dict(item)
            # Process nested image in tool result
            if "image" in item:
                processed_item["image"] = _ensure_image_base64(item["image"])
            # Process nested document in tool result
            if "document" in item:
                processed_item["document"] = _ensure_document_base64(item["document"])
            processed_content.append(processed_item)
        else:
            processed_content.append(item)

    result = dict(tool_result)
    result["content"] = processed_content
    return result


def _convert_content_block(content_item: Any) -> MessageContent:
    """Convert a content block to MessageContent model

    Handles all Bedrock Converse API content types:
    - text: Plain text content
    - toolUse: Tool/function call
    - toolResult: Result from tool execution
    - image: Image content
    - document: Document content
    - reasoningContent: Chain-of-thought reasoning (Claude extended thinking, GPT reasoning, etc.)
    """
    # Handle different content types
    if isinstance(content_item, dict):
        content_type = None
        text = None
        tool_use = None
        tool_result = None
        image = None
        document = None
        reasoning_content = None

        # Determine content type
        if "text" in content_item:
            content_type = "text"
            text = content_item["text"]
        elif "toolUse" in content_item:
            content_type = "toolUse"
            tool_use = content_item["toolUse"]
        elif "toolResult" in content_item:
            content_type = "toolResult"
            # Process tool result to ensure images are base64 encoded
            tool_result = _process_tool_result_content(content_item["toolResult"])
        elif "image" in content_item:
            content_type = "image"
            # Ensure image is base64 encoded
            image = _ensure_image_base64(content_item["image"])
        elif "document" in content_item:
            content_type = "document"
            # Ensure document is base64 encoded (raw bytes from multimodal input)
            document = _ensure_document_base64(content_item["document"])
        elif "reasoningContent" in content_item:
            # Handle reasoning content (extended thinking from Claude 3.7+, GPT, etc.)
            # Preserve the full structure including reasoningText and signature
            content_type = "reasoningContent"
            reasoning_content = content_item["reasoningContent"]
        else:
            # Unknown type - log warning and preserve as-is
            # Don't stringify, just store as text with a note
            logger.warning(f"Unknown content block type with keys: {list(content_item.keys())}")
            content_type = "text"
            text = str(content_item)

        return MessageContent(
            type=content_type,
            text=text,
            tool_use=tool_use,
            tool_result=tool_result,
            image=image,
            document=document,
            reasoning_content=reasoning_content,
        )
    else:
        # Handle non-dict content (shouldn't happen but be defensive)
        return MessageContent(type="text", text=str(content_item))


def _convert_message_to_response(msg: Message, session_id: str, sequence_number: int, message_id: Optional[str] = None) -> MessageResponse:
    """
    Convert a Message model to MessageResponse model for API response

    Args:
        msg: Message model
        session_id: Session identifier
        sequence_number: 0-based sequence number of the message
        message_id: Optional message ID (deprecated, computed from session_id and sequence)

    Returns:
        MessageResponse model with predictable ID format: msg-{sessionId}-{index}
    """
    # Always compute message_id from session_id and sequence_number (0-based)
    # Format: msg-{sessionId}-{index}
    computed_id = f"msg-{session_id}-{sequence_number}"

    # Convert metadata to dict if it's a MessageMetadata object
    metadata_dict = None
    citations = None
    if msg.metadata:
        metadata_dict = msg.metadata.model_dump(exclude_none=True, by_alias=True)

        # Extract citations from metadata (they're stored there but should be top-level in response)
        # Citations are removed from metadata_dict to avoid duplication
        if isinstance(metadata_dict, dict) and "citations" in metadata_dict:
            citations_data = metadata_dict.pop("citations")
            # Convert citation dicts to Citation objects for type validation
            if citations_data:
                try:
                    citations = [Citation(**c) for c in citations_data]
                except Exception as e:
                    logger.warning(f"Failed to parse citations for message {computed_id}: {e}")
                    citations = None

    continuation = is_continuation_prompt(msg.role, [block.text if block.type == "text" else None for block in msg.content])

    return MessageResponse(
        id=computed_id,
        role=msg.role,
        content=msg.content,
        created_at=msg.timestamp or "",
        metadata=metadata_dict,
        citations=citations,
        continuation=True if continuation else None,
    )


def _get_message_role(msg: Any) -> str:
    """
    Extract the role from a message for logging purposes.

    Args:
        msg: Message data (dict or SessionMessage object)

    Returns:
        Role string ("user" or "assistant")
    """
    if isinstance(msg, dict):
        return msg.get("role", "assistant")

    # Handle SessionMessage object (from AgentCore Memory)
    inner_message = getattr(msg, "message", None)
    if inner_message:
        if isinstance(inner_message, dict):
            return inner_message.get("role", "assistant")
        return getattr(inner_message, "role", "assistant")

    return getattr(msg, "role", "assistant")


def _convert_message(msg: Any, metadata: Any = None) -> Message:
    """
    Convert a session message to Message model

    Args:
        msg: Message data (dict or SessionMessage object)
        metadata: Optional metadata (MessageMetadata dict or object)

    Returns:
        Message with embedded metadata
    """
    # Extract role and content
    if isinstance(msg, dict):
        role = msg.get("role", "assistant")
        content = msg.get("content", [])
        timestamp = msg.get("timestamp")
    else:
        # Handle SessionMessage object (from AgentCore Memory)
        # SessionMessage has a nested 'message' field that contains the actual Message
        inner_message = getattr(msg, "message", None)
        if inner_message:
            # The inner message can be either a dict or an object
            if isinstance(inner_message, dict):
                role = inner_message.get("role", "assistant")
                content = inner_message.get("content", [])
            else:
                role = getattr(inner_message, "role", "assistant")
                content = getattr(inner_message, "content", [])
        else:
            # Fallback: try to get role/content directly (shouldn't happen)
            role = getattr(msg, "role", "assistant")
            content = getattr(msg, "content", [])

        # SessionMessage uses created_at field
        timestamp = getattr(msg, "created_at", None)

    # Convert content blocks
    content_blocks = []
    if isinstance(content, list):
        content_blocks = [_convert_content_block(item) for item in content]
    elif isinstance(content, str):
        # Handle simple string content
        content_blocks = [MessageContent(type="text", text=content)]

    # Convert metadata if present
    message_metadata = None
    if metadata:
        if isinstance(metadata, dict):
            try:
                message_metadata = MessageMetadata(**metadata)
            except Exception as e:
                logger.error(f"Failed to parse message metadata: {e}")
        elif isinstance(metadata, MessageMetadata):
            message_metadata = metadata

    return Message(role=role, content=content_blocks, timestamp=str(timestamp) if timestamp else None, metadata=message_metadata)


_Page = TypeVar("_Page")


def _apply_pagination(messages: List[_Page], limit: Optional[int] = None, next_token: Optional[str] = None) -> Tuple[List[_Page], Optional[str]]:
    """
    Apply pagination to a list of messages

    Args:
        messages: List of messages (should be sorted by sequence)
        limit: Maximum number of messages to return
        next_token: Pagination token (sequence number to start from)

    Returns:
        Tuple of (paginated messages, next_token if more messages exist)
    """
    start_index = 0

    # Decode next_token if provided (it's a base64-encoded sequence number)
    if next_token:
        try:
            decoded = base64.b64decode(next_token).decode("utf-8")
            start_index = int(decoded)
        except Exception as e:
            logger.warning(f"Invalid next_token: {e}, starting from beginning")
            start_index = 0

    # Apply start index
    paginated_messages = messages[start_index:]

    # Apply limit
    if limit and limit > 0:
        paginated_messages = paginated_messages[:limit]
        # Check if there are more messages
        if start_index + limit < len(messages):
            next_seq = start_index + limit
            next_token = base64.b64encode(str(next_seq).encode("utf-8")).decode("utf-8")
        else:
            next_token = None
    else:
        next_token = None

    return paginated_messages, next_token


def _archived_turn_messages(session_id: str, turns: List[Any]) -> List[MessageResponse]:
    """Archived turns as the messages the SPA renders: text only, original ids.

    Each turn becomes its user message at ``msg-{session}-{messageIndex}`` (the
    id a search hit jumps to) and, when it has a reply, one assistant message
    at ``messageIndex + 1``, which in the original history is always the first
    assistant message of that turn. Tool calls, attachments and reasoning were
    never archived, so they are not here.
    """
    responses: List[MessageResponse] = []
    for turn in turns:
        if turn.user_text:
            responses.append(
                MessageResponse(
                    id=f"msg-{session_id}-{turn.message_index}",
                    role="user",
                    content=[MessageContent(type="text", text=turn.user_text)],
                    created_at=turn.created_at,
                )
            )
        if turn.assistant_text:
            responses.append(
                MessageResponse(
                    id=f"msg-{session_id}-{turn.message_index + 1}",
                    role="assistant",
                    content=[MessageContent(type="text", text=turn.assistant_text)],
                    created_at=turn.created_at,
                )
            )
    return responses


async def _get_archived_messages(
    session_id: str,
    user_id: str,
    limit: Optional[int],
    next_token: Optional[str],
    pending_interrupts: List[Any],
) -> Optional[MessagesListResponse]:
    """The conversation archive's copy of a session Memory no longer holds, or None.

    Only reached when Memory returned no message at all, so a session with
    live events never pays for it. A brand-new session pays one S3 listing that
    finds nothing. Never raises: a failed read is the same empty history the
    caller would have shown anyway.
    """
    import asyncio

    from apis.shared.sessions.preview import is_preview_session

    if is_preview_session(session_id):
        return None
    try:
        from apis.shared.conversation_archive import read_session_turns

        turns = await asyncio.to_thread(read_session_turns, user_id, session_id)
    except Exception as e:  # noqa: BLE001 - see docstring
        logger.warning(f"Conversation archive fallback failed: {type(e).__name__}")
        return None
    if not turns:
        return None

    messages = _archived_turn_messages(session_id, turns)
    page, next_page_token = _apply_pagination(messages, limit, next_token)
    logger.info(f"Memory held no events; served {len(messages)} messages from the conversation archive")
    return MessagesListResponse(
        messages=page,
        next_token=next_page_token,
        pending_interrupts=pending_interrupts,
        from_archive=True,
    )


async def get_messages_from_cloud(
    session_id: str, user_id: str, limit: Optional[int] = None, next_token: Optional[str] = None
) -> MessagesListResponse:
    """
    Retrieve messages from AgentCore Memory

    Args:
        session_id: Session identifier
        user_id: User identifier
        limit: Maximum number of messages to return (optional)
        next_token: Pagination token for retrieving next page (optional)

    Returns:
        MessagesListResponse with paginated conversation history
    """
    memory_id = os.environ.get("AGENTCORE_MEMORY_ID")
    aws_region = os.environ.get("AWS_REGION", "us-west-2")

    if not memory_id:
        raise ValueError("AGENTCORE_MEMORY_ID environment variable not set")

    # Create AgentCore Memory config
    config = AgentCoreMemoryConfig(
        memory_id=memory_id,
        session_id=session_id,
        actor_id=user_id,
        enable_prompt_caching=False,  # Not needed for reading
    )

    # On the process-wide session: a manager built without one builds a fresh
    # boto3 Session and clients per conversation open, and that garbage is
    # freed only by a full GC that stalls every stream in the process
    # (AgentCore SDK #785).
    #
    # Persistence stays on, although this only reads: the constructor writes the
    # session's SESSION record when there is none. That record is written once,
    # so it expires before the newer messages of a long-lived conversation, and
    # without it the Runtime restores no history. Opening the conversation puts
    # it back before the next turn.
    session_manager = AgentCoreMemorySessionManager(
        agentcore_memory_config=config, region_name=aws_region, boto_session=shared_boto_session()
    )

    logger.info(f"Retrieving messages from AgentCore Memory - Session: {session_id}, User: {user_id}")

    try:
        # Fetch messages and metadata in parallel for better performance
        import asyncio

        async def fetch_messages():
            """Fetch messages from AgentCore Memory.

            Note: AgentCore Memory's list_events API does not filter by
            agent_id — it returns ALL messages for the session regardless
            of which agent stored them.  A single fetch with any agent_id
            is sufficient; fetching twice (e.g. "default" + "voice") would
            return identical results and cause duplication.
            """
            return await asyncio.to_thread(
                checked_read, session_manager, session_manager.list_messages, session_id, "default"
            )

        async def fetch_metadata():
            """Fetch metadata from DynamoDB"""
            from .metadata import get_all_message_metadata

            return await get_all_message_metadata(session_id, user_id)

        async def fetch_pending_interrupts():
            """Fetch pending OAuth consent interrupts from session metadata.

            Returns an empty list when the session has none — the only signal
            the frontend needs to know whether a refresh-restored conversation
            still has a paused turn awaiting consent.
            """
            from .metadata import get_pending_interrupts

            return await get_pending_interrupts(session_id, user_id)

        async def fetch_ui_resources():
            """Fetch persisted MCP App UI resources (SEP-1865) for reload.

            Sync DynamoDB query off the session GSI; runs in a thread pool.
            Empty when the table is absent (dev) or the feature is off.
            """
            from apis.shared.mcp_apps.ui_resource_store import get_ui_resource_store

            return await asyncio.to_thread(
                get_ui_resource_store().list_for_session,
                session_id=session_id,
                user_id=user_id,
            )

        async def fetch_tool_summaries():
            """Fetch persisted model-generated tool-batch summaries.

            Sync DynamoDB query off the session GSI; runs in a thread pool.
            Empty when the table is absent (dev) or nothing was summarized.
            """
            from apis.shared.tool_summaries import get_tool_summary_store

            return await asyncio.to_thread(
                get_tool_summary_store().list_for_session,
                session_id=session_id,
                user_id=user_id,
            )

        async def fetch_source_provenance():
            """Fetch persisted source-provenance verdicts.

            Sync DynamoDB query off the session GSI; runs in a thread pool.
            Empty when the table is absent (dev), the flag is off, or nothing
            was verified.
            """
            from apis.shared.feature_flags import source_provenance_enabled

            if not source_provenance_enabled():
                return []
            from apis.shared.files.provenance_store import get_source_provenance_store

            return await asyncio.to_thread(
                get_source_provenance_store().list_for_session,
                session_id=session_id,
                user_id=user_id,
            )

        async def fetch_extractions():
            """Fetch persisted structured-extraction runs.

            Sync DynamoDB query off the session GSI; runs in a thread pool.
            Empty when the table is absent (dev), the flag is off, or nothing
            was extracted.
            """
            from apis.shared.feature_flags import document_extract_enabled

            if not document_extract_enabled():
                return []
            from apis.shared.extraction.extraction_store import get_extraction_store

            return await asyncio.to_thread(
                get_extraction_store().list_for_session,
                session_id=session_id,
                user_id=user_id,
            )

        async def fetch_handoffs():
            """Handoff rows on a source and ``spawnedFrom`` on a target (handoffs spec §4.3).

            Reads the raw META row: the ``SessionMetadata`` model behind
            ``get_pending_interrupts`` doesn't carry ``spawnedFrom``. Nothing
            at all while ``HANDOFFS_ENABLED`` is off. Workflow runs (workflow-runs
            spec §9) ride beside them, first page only, and only while
            ``WORKFLOW_RUNS_ENABLED`` is on.
            """
            from apis.shared.feature_flags import handoffs_enabled

            if not handoffs_enabled():
                return [], None, [], []
            from apis.shared.handoff.replay import (
                load_delivery_replay,
                load_handoff_replay,
                load_workflow_run_replay,
            )

            from .metadata import load_session_meta

            async def handoff_rows():
                meta = await load_session_meta(session_id, user_id)
                return await load_handoff_replay(session_id, user_id, meta.row)

            async def workflow_runs():
                if next_token:
                    return []
                return await load_workflow_run_replay(session_id, user_id)

            (handoffs, spawned), deliveries, runs = await asyncio.gather(
                handoff_rows(), load_delivery_replay(session_id, user_id), workflow_runs()
            )
            return handoffs, spawned, deliveries, runs

        async def fetch_rewind():
            """Which stored messages a rewind has hidden (rewind spec §4).

            ``None`` while the flag is off, so the response carries no
            ``nextMessageIndex`` and every message shows, exactly as before.
            """
            from apis.shared.feature_flags import session_rewind_enabled

            if not session_rewind_enabled():
                return None
            from .metadata import get_session_rewind

            return await get_session_rewind(session_id, user_id)

        async def fetch_thread_posts():
            """A standing thread's posts (chief-of-staff-thread.md §4.5). First page only.

            One ``SessionLookupIndex`` query beside the others; nothing while the flag is off.
            """
            from apis.shared.feature_flags import standing_threads_enabled

            if next_token or not standing_threads_enabled():
                return []
            from apis.shared.threads.posting import ThreadPostStore

            return await asyncio.to_thread(
                ThreadPostStore().list_for_session, session_id=session_id, user_id=user_id
            )

        # Run fetches in parallel
        (
            messages_raw,
            metadata_index,
            pending_interrupts,
            ui_resource_rows,
            tool_summary_rows,
            source_provenance_rows,
            extraction_rows,
            handoff_replay,
            rewind_state,
            thread_posts,
        ) = await asyncio.gather(
            fetch_messages(),
            fetch_metadata(),
            fetch_pending_interrupts(),
            fetch_ui_resources(),
            fetch_tool_summaries(),
            fetch_source_provenance(),
            fetch_extractions(),
            fetch_handoffs(),
            fetch_rewind(),
            fetch_thread_posts(),
        )

        messages_raw = list(messages_raw or [])

        if not messages_raw:
            archived = await _get_archived_messages(session_id, user_id, limit, next_token, pending_interrupts)
            if archived is not None:
                return archived

        logger.info(f"AgentCore Memory returned {len(messages_raw)} raw messages")
        logger.info(f"Metadata index contains {len(metadata_index)} entries")
        logger.info(f"🔑 Metadata index keys: {sorted(metadata_index.keys())}")

        # Hidden messages keep their physical index out of the response but
        # never out of the numbering: ids stay ``msg-{session}-{physical}``, so
        # a rewound message's feedback, cost row and displayText can never
        # attach to the message that later takes its place on screen.
        visible_raw = rewind_state.visible(messages_raw) if rewind_state is not None else list(enumerate(messages_raw))

        # Convert to our Message model
        messages = []
        for idx, msg in visible_raw:
            try:
                # Look up metadata: try plain index first (text chat),
                # then "voice:<idx>" prefix (voice chat metadata).
                metadata = metadata_index.get(str(idx))
                if metadata is None:
                    metadata = metadata_index.get(f"voice:{idx}")

                msg_role = _get_message_role(msg)

                if metadata:
                    logger.debug(f"🔗 Joined metadata for message {idx} ({msg_role})")
                elif msg_role == "user":
                    logger.debug(f"📝 User message {idx} - no cost metadata (expected)")
                else:
                    logger.warning(f"⚠️ No metadata found for assistant message {idx}")

                messages.append((idx, _convert_message(msg, metadata=metadata)))
            except Exception as e:
                logger.error(f"Error converting message {idx}: {e}", exc_info=True)
                continue

        logger.info(f"Retrieved {len(messages)} messages from AgentCore Memory with metadata")

        # Apply pagination
        paginated_messages, next_page_token = _apply_pagination(messages, limit, next_token)

        # Convert to MessageResponse format. Each message carries its own
        # physical index, which is the page offset plus its position only
        # while nothing is hidden.
        message_responses = [_convert_message_to_response(msg, session_id, idx) for idx, msg in paginated_messages]

        # MCP Apps (SEP-1865): replay persisted UI resources so the
        # `mcp-app-frame` survives a reload. The inline `ui_resource` event
        # never re-streams, so without this the App falls back to a plain
        # tool card. Shape each row like the live SSE event the SPA already
        # consumes, and prefer this process's sandbox origin when wired
        # (freshest), else the value captured at write time. First page only:
        # the SPA keys by toolUseId and holds them all regardless of which
        # message page renders the correlated tool_use block.
        ui_resources: List[Dict[str, Any]] = []
        if not next_token:
            fresh_origin = os.environ.get(
                "AGENTCORE_MCP_APPS_SANDBOX_ORIGIN", ""
            ).strip()
            for row in ui_resource_rows:
                ui_resources.append(
                    {
                        "type": "ui_resource",
                        "toolUseId": row.get("toolUseId", ""),
                        "resourceUri": row.get("resourceUri", ""),
                        "html": row.get("html", ""),
                        "mimeType": row.get("mimeType", ""),
                        "csp": row.get("csp") or {},
                        "permissions": row.get("permissions") or {},
                        "sandboxOrigin": fresh_origin or row.get("sandboxOrigin", ""),
                    }
                )

        # Tool-batch summaries: the `tool_group_summary` SSE is emitted once
        # mid-turn and never re-streams, so without this replay a reloaded
        # conversation silently downgrades from the model's prose line to the
        # SPA's deterministic formatter. First page only — the SPA keys them by
        # toolUseId and holds them all regardless of which page renders the
        # correlated tool_use block (same reasoning as uiResources above).
        tool_summaries: List[Dict[str, Any]] = []
        if not next_token:
            tool_summaries = [
                {
                    "batchId": row.get("batchId", ""),
                    "toolUseIds": row.get("toolUseIds") or [],
                    "summary": row.get("summary", ""),
                }
                for row in tool_summary_rows
                if row.get("summary")
            ]

        # Source provenance: the `source_provenance` SSE is emitted once
        # mid-turn and never re-streams. Without this replay a reloaded
        # conversation shows the cited values with no provenance at all, and the
        # state a reader most needs is `quote_unsupported` — a verdict that
        # vanishes on refresh reads as a clean answer. First page only, same
        # reasoning as toolSummaries above.
        source_provenance: List[Dict[str, Any]] = []
        if not next_token:
            source_provenance = [
                {
                    "toolUseId": row.get("toolUseId", ""),
                    "claims": row.get("claims") or [],
                }
                for row in source_provenance_rows
                if row.get("claims")
            ]

        # Structured extraction: the `document_extraction` SSE is emitted once
        # mid-turn and never re-streams. Without this replay a reloaded
        # conversation mentions values with no table and no provenance behind
        # them — and a `quote_unsupported` that vanishes on refresh reads as a
        # clean answer, exactly as above. First page only, same reasoning.
        extractions: List[Dict[str, Any]] = []
        if not next_token:
            extractions = [row for row in extraction_rows if row.get("fields")]

        # Handoffs: the rows a source thread shows after `sourceMessageIndex`,
        # and the link a target's first bubble labels. First page only, like
        # the replays above; the SPA places rows by index, not by page.
        # Pending deliveries are composer cards, not thread content, so they ride
        # the first page with the rest.
        handoff_rows, spawned_from, deliveries, workflow_runs = (
            handoff_replay if not next_token else ([], None, [], [])
        )

        return MessagesListResponse(
            messages=message_responses,
            next_token=next_page_token,
            pending_interrupts=pending_interrupts,
            ui_resources=ui_resources,
            tool_summaries=tool_summaries,
            source_provenance=source_provenance,
            extractions=extractions,
            handoffs=handoff_rows,
            spawned_from=spawned_from,
            deliveries=deliveries,
            workflow_runs=workflow_runs,
            thread_posts=thread_posts,
            next_message_index=len(messages_raw) if rewind_state is not None else None,
        )

    except Exception as e:
        logger.error(f"Error retrieving messages from AgentCore Memory: {e}")
        raise


def list_stored_messages(session_id: str, user_id: str) -> List[Dict[str, Any]]:
    """Every stored message of a session as ``{role, content}``, in physical order. Blocking.

    The same ``list_messages`` read ``get_messages_from_cloud`` does, without
    the metadata joins, so its positions are the message ids' indices. Raises
    on misconfiguration, and ``MemoryReadFailed`` when Memory can't be read.

    Never writes. The SDK's manager records a session it doesn't find as soon as
    it is built, and the scheduled-runs worker, which reads a standing thread's
    closed day here, may only read Memory.
    """
    if not AGENTCORE_MEMORY_AVAILABLE:
        raise RuntimeError("bedrock_agentcore package is required")
    memory_id = os.environ.get("AGENTCORE_MEMORY_ID")
    if not memory_id:
        raise ValueError("AGENTCORE_MEMORY_ID environment variable not set")
    config = AgentCoreMemoryConfig(
        memory_id=memory_id,
        session_id=session_id,
        actor_id=user_id,
        enable_prompt_caching=False,
        persistence_mode=PersistenceMode.NONE,
    )
    session_manager = AgentCoreMemorySessionManager(
        agentcore_memory_config=config,
        region_name=os.environ.get("AWS_REGION", "us-west-2"),
        boto_session=shared_boto_session(),
    )
    stored: List[Dict[str, Any]] = []
    for msg in checked_read(session_manager, session_manager.list_messages, session_id, "default"):
        inner = msg if isinstance(msg, dict) else getattr(msg, "message", None)
        if isinstance(inner, dict):
            stored.append({"role": inner.get("role"), "content": inner.get("content") or []})
        else:
            stored.append({"role": getattr(inner, "role", None), "content": getattr(inner, "content", None) or []})
    return stored


# The Memory SDK keeps its own records in a session's event stream beside the
# messages: a ``SESSION`` event when the session is created and ``AGENT`` events
# for agent state, each tagged with this metadata key. Message events carry no
# such tag, so "is there a message?" is "is there an event without it?".
_SDK_STATE_METADATA_KEY = "stateType"


def _first_message_event(memory_id: str, actor_id: str, session_id: str) -> bool:
    """Whether the session's event stream holds any message event. Blocking."""
    from apis.shared.aws_clients import get_client

    client = get_client("bedrock-agentcore", region_name=os.environ.get("AWS_REGION", "us-west-2"))
    params: Dict[str, Any] = {
        "memoryId": memory_id,
        "actorId": actor_id,
        "sessionId": session_id,
        "maxResults": 1,
        "includePayloads": False,
        "filter": {
            "eventMetadata": [
                {"left": {"metadataKey": _SDK_STATE_METADATA_KEY}, "operator": "NOT_EXISTS"}
            ]
        },
    }
    # The filter is applied server-side, but a page may still come back empty
    # with a continuation token; only an empty page WITHOUT one means "none".
    while True:
        response = client.list_events(**params)
        if response.get("events"):
            return True
        token = response.get("nextToken")
        if not token:
            return False
        params["nextToken"] = token


async def session_has_messages(session_id: str, user_id: str) -> bool:
    """True when the session has at least one persisted message, from any agent.

    An existence check, and priced like one: one ``ListEvents`` with
    ``maxResults=1``, no payloads, filtered server-side to events that are not
    the SDK's own state records. It replaces ``get_messages(limit=1)``, which
    read the WHOLE history plus its metadata, interrupts, UI resources and
    tool summaries to return one message — ~540ms on a new conversation's first
    agent turn on dev, growing with history — and, by constructing an
    ``AgentCoreMemorySessionManager``, wrote a ``SESSION`` event into a session
    that did not have one yet. The agent's own session manager creates that
    event when the turn's agent is built, as it does on every plain turn.

    Fails open: if the read itself fails this logs and returns False — the
    same answer the old path gave, because the SDK swallowed a failed
    ``ListEvents`` into an empty history.
    """
    import asyncio

    memory_id = os.environ.get("AGENTCORE_MEMORY_ID")
    if not memory_id:
        raise ValueError("AGENTCORE_MEMORY_ID environment variable not set")
    try:
        return await asyncio.to_thread(_first_message_event, memory_id, user_id, session_id)
    except Exception as e:  # noqa: BLE001 - an unanswerable check must not fail the turn
        logger.warning(f"Could not check session {session_id} for messages: {type(e).__name__}: {e}")
        return False


async def get_messages(session_id: str, user_id: str, limit: Optional[int] = None, next_token: Optional[str] = None) -> MessagesListResponse:
    """
    Retrieve messages for a session and user with pagination support.

    Args:
        session_id: Session identifier
        user_id: User identifier
        limit: Maximum number of messages to return (optional)
        next_token: Pagination token for retrieving next page (optional)

    Returns:
        MessagesListResponse with paginated conversation history

    Raises:
        RuntimeError: If AgentCore Memory package is not available
    """
    if not AGENTCORE_MEMORY_AVAILABLE:
        raise RuntimeError(
            "bedrock_agentcore package is required. "
            "Install with: uv sync --extra agentcore"
        )
    return await get_messages_from_cloud(session_id, user_id, limit, next_token)
