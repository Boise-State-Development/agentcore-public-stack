"""Assistant service layer

This service handles storing and retrieving assistant data using DynamoDB.

Architecture:
- Cloud: Stores assistants in DynamoDB table specified by DYNAMODB_ASSISTANTS_TABLE_NAME
"""

import base64
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from .models import AgentBinding, AgentModelConfig, Assistant, ResponseStrictness
from .serialization import from_ddb, to_ddb_safe
from apis.shared.blocking_io import run_blocking
from apis.shared.dynamo_errors import is_missing_index_error, log_missing_index
from apis.shared.timestamps import to_iso, utc_now_iso

logger = logging.getLogger(__name__)


def _generate_assistant_id() -> str:
    """Generate a unique assistant ID with AST prefix"""
    return f"ast-{uuid.uuid4().hex[:12]}"


def new_assistant_id() -> str:
    """A new Agent id, for writers that build the record themselves (``apis.shared.personal_assistants``)."""
    return _generate_assistant_id()


def _get_current_timestamp() -> str:
    """Get current timestamp in ISO 8601 format"""
    return utc_now_iso()


async def create_assistant_draft(owner_id: str, owner_name: str, name: Optional[str] = None) -> Assistant:
    """
    Create a minimal draft assistant with auto-generated ID

    This is used when the user clicks "Create New" to immediately
    generate an assistant ID that can be used for tagging documents.

    Args:
        owner_id: User identifier who owns this assistant (internal)
        owner_name: Display name of the owner (public)
        name: Optional assistant name (defaults to "Untitled Assistant")

    Returns:
        Assistant object with status=DRAFT
    """
    now = _get_current_timestamp()
    assistant_id = _generate_assistant_id()

    # Get vector index name from environment (defaults to 'assistants-index' if not set)
    vector_index_id = os.environ.get("S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME", "assistants-index")

    assistant = Assistant(
        assistant_id=assistant_id,
        owner_id=owner_id,
        owner_name=owner_name,
        name=name or "Untitled Assistant",
        description="",
        instructions="",
        vector_index_id=vector_index_id,
        visibility="PRIVATE",
        tags=[],
        starters=[],
        usage_count=0,
        created_at=now,
        updated_at=now,
        status="DRAFT",
    )

    # Store the draft assistant
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    await _create_assistant_cloud(assistant, assistants_table)

    return assistant


async def create_assistant(
    owner_id: str,
    owner_name: str,
    name: str,
    description: str,
    instructions: str,
    vector_index_id: Optional[str] = None,
    visibility: str = "PRIVATE",
    tags: Optional[List[str]] = None,
    starters: Optional[List[str]] = None,
    emoji: Optional[str] = None,
    bindings: Optional[List[AgentBinding]] = None,
    model_settings: Optional[AgentModelConfig] = None,
    tagline: Optional[str] = None,
    show_citations: bool = True,
    allow_document_download: bool = True,
    response_strictness: ResponseStrictness = "balanced",
    voice_enabled: bool = False,
    voice_instructions_only: bool = True,
    project_id: Optional[str] = None,
) -> Assistant:
    """
    Create a complete assistant with all required fields

    Pass ``project_id`` only from the Shared Projects service: it marks the record as that
    project's hidden harness (``kind="project"``), which changes how every access check,
    list and store surface treats it.

    Args:
        owner_id: User identifier who owns this assistant (internal)
        owner_name: Display name of the owner (public)
        name: Assistant display name
        description: Short summary for UI cards
        instructions: System prompt for the assistant
        vector_index_id: Optional S3 vector index name (defaults to S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME from environment)
        visibility: Access control (PRIVATE, PUBLIC, SHARED)
        tags: Search keywords
        starters: Conversation starter prompts

    Returns:
        Assistant object with status=COMPLETE
    """
    now = _get_current_timestamp()
    assistant_id = _generate_assistant_id()

    # Get vector index name from environment
    if not vector_index_id:
        vector_index_id = os.environ.get("S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME")

    assistant = Assistant(
        assistant_id=assistant_id,
        owner_id=owner_id,
        owner_name=owner_name,
        name=name,
        description=description,
        instructions=instructions,
        vector_index_id=vector_index_id,
        visibility=visibility,
        tags=tags or [],
        starters=starters or [],
        emoji=emoji,
        usage_count=0,
        created_at=now,
        updated_at=now,
        status="COMPLETE",
        bindings=bindings,
        model_settings=model_settings,
        tagline=tagline,
        show_citations=show_citations,
        allow_document_download=allow_document_download,
        response_strictness=response_strictness,
        voice_enabled=voice_enabled,
        voice_instructions_only=voice_instructions_only,
        kind="project" if project_id else None,
        project_id=project_id,
    )

    # Store the assistant
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    await _create_assistant_cloud(assistant, assistants_table)

    return assistant


def assistant_item(assistant: Assistant) -> dict:
    """The DynamoDB item for a new Agent record, with its index keys.

    Shared with ``apis.shared.personal_assistants``, which writes a personal copy in a
    transaction with its pointer rather than through ``create_assistant``.
    """
    # to_ddb_safe: modelConfig.params / binding config may carry floats, which
    # DynamoDB rejects — convert to Decimal on the whole item (strings pass through).
    item = to_ddb_safe(assistant.model_dump(by_alias=True, exclude_none=True))
    item["PK"] = f"AST#{assistant.assistant_id}"
    item["SK"] = "METADATA"

    # Add GSI keys for owner listings
    item["GSI_PK"] = f"OWNER#{assistant.owner_id}"
    item["GSI_SK"] = f"STATUS#{assistant.status}#CREATED#{assistant.created_at}"

    # Add GSI2 keys for visibility-based listings (VisibilityStatusIndex)
    # Reuse GSI_SK since both indexes use the same sort key pattern
    item["GSI2_PK"] = f"VISIBILITY#{assistant.visibility}"
    item["GSI2_SK"] = item["GSI_SK"]  # Reuse the same sort key value
    return item


async def _create_assistant_cloud(assistant: Assistant, table_name: str) -> None:
    """
    Store assistant in DynamoDB

    Args:
        assistant: Assistant object to store
        table_name: DynamoDB table name from DYNAMODB_ASSISTANTS_TABLE_NAME env var
    """
    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        table.put_item(Item=assistant_item(assistant))

        logger.info(f"💾 Stored assistant {assistant.assistant_id} in DynamoDB table {table_name}")

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        logger.error(f"Failed to store assistant in DynamoDB: {error_code} - {e}")
        raise
    except Exception as e:
        logger.error(f"Failed to store assistant in DynamoDB: {e}")
        raise


async def get_assistant(assistant_id: str, owner_id: str) -> Optional[Assistant]:
    """
    Retrieve assistant by ID

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (for ownership verification)

    Returns:
        Assistant object if found and owned by user, None otherwise
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    return await _get_assistant_cloud(assistant_id, owner_id, assistants_table)


def is_project_harness(assistant: Optional[Assistant]) -> bool:
    """True for a Shared Project's hidden harness Agent.

    Means "access resolves through project membership" as well as "hidden". Where a
    call site means only "hidden from Agent surfaces", it asks ``is_hidden_agent``
    instead, so a personal assistant is hidden there too (personal-assistants §4.1).
    """
    return bool(assistant) and getattr(assistant, "kind", None) == "project"


def is_personal_assistant(assistant: Optional[Assistant]) -> bool:
    """True for a user's personal assistant: a copy of an admin blueprint (personal-assistants §4.1).

    Its owner is the only person who can reach it, and only ``/assistant`` writes it.
    """
    return bool(assistant) and getattr(assistant, "kind", None) == "personal"


def is_hidden_agent(assistant: Optional[Assistant]) -> bool:
    """True for an Agent that no Agent surface shows or edits: a harness or a personal copy.

    Hidden means not listed, pinned, shared, published, duplicated, or edited or deleted
    through the Agent routes. It says nothing about who may *run* it: a harness answers
    to project membership (``is_project_harness``), a personal copy to its owner alone.
    """
    return is_project_harness(assistant) or is_personal_assistant(assistant)


def _personal_assistant_permission(assistant: Assistant, user_id: str) -> Optional[str]:
    """The caller's permission on a personal copy: ``viewer`` for its owner, nothing for anyone else.

    ``viewer``, not ``owner``: the owner runs their copy, but every generic Agent write
    route (edit, documents, sync policies, shares, skill pins) gates on owner or editor,
    so each refuses the copy without needing its own check. Only ``/assistant`` writes
    it, from the blueprint and the user's own fields (personal-assistants §4.1).
    """
    return "viewer" if assistant.owner_id == user_id else None


def _project_harness_role(assistant: Assistant, user_id: str, user_email: Optional[str]) -> Optional[str]:
    """The caller's agent permission on a harness: their project role, read-only if archived.

    An archived project is read-only for everyone (shared-projects 1.2), so its harness
    is too: every member resolves as a viewer, which every agent write route refuses.

    While ``PROJECTS_ENABLED`` is off nobody has a role, the harness's creator included:
    the kill switch has to stop the harness everywhere it is reachable (chat turns on
    inference-api, the agent document and sync routes on app-api), not only the
    ``/projects`` surface.

    Imported lazily: ``apis.shared.projects`` creates harnesses through this module, and
    ``access`` is the one projects module that does not import back.
    """
    from apis.shared.feature_flags import projects_enabled
    from apis.shared.projects.access import resolve_project_role

    if not assistant.project_id or not projects_enabled():
        return None
    project, role = resolve_project_role(assistant.project_id, user_id, user_email)
    if role and project is not None and project.status == "archived":
        return "viewer"
    return role


async def get_assistant_with_access_check(
    assistant_id: str,
    user_id: str,
    user_email: str = None,
    *,
    resolve_public_share: bool = False,
) -> Tuple[Optional[Assistant], Optional[str]]:
    """
    Retrieve assistant by ID with visibility-based access control.

    Checks visibility:
    - PRIVATE: Only the owner, or a user with an *editor* share record (the same
      editor ``resolve_assistant_permission`` lets write it). A viewer share on a
      PRIVATE assistant is still refused.
    - PUBLIC: Anyone can access (returns "viewer" for non-owners). With
      ``resolve_public_share=True`` a caller with a share record gets that share's
      permission instead, so an editor of a published agent can load what they may
      save. Off by default so the chat-turn path pays no extra DynamoDB read.
    - SHARED: Only owner or users with share records can access

    Returns:
        Tuple of (assistant, permission). Permission is one of:
        - "owner" — caller owns the assistant
        - "editor" — caller has an editor share record
        - "viewer" — caller has a viewer share record OR assistant is PUBLIC
        - None — assistant not found or access denied

        (None, None) means either not found (404) or access denied (403).
        Caller must distinguish via assistant_exists() if it needs the distinction.
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    # Get assistant without ownership check first
    assistant = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)

    if not assistant:
        return None, None

    # A project's harness answers to project membership, never to its own owner field
    # or visibility — so this runs first, or a transferred-away owner keeps full access.
    if is_project_harness(assistant):
        role = await run_blocking(_project_harness_role, assistant, user_id, user_email)
        return (assistant, role) if role else (None, None)

    # A personal copy is its owner's alone: no share record, editor or visibility reaches it.
    if is_personal_assistant(assistant):
        permission = _personal_assistant_permission(assistant, user_id)
        return (assistant, permission) if permission else (None, None)

    # Owner always has full access regardless of visibility
    if assistant.owner_id == user_id:
        return assistant, "owner"

    # Non-owner access depends on visibility
    if assistant.visibility == "PRIVATE":
        # An editor share outlives a switch to PRIVATE, and the write routes
        # (resolve_assistant_permission) still honour it — so the read must too,
        # or the editor can save an agent they cannot open. The share lookup runs
        # only on this former deny path, so nobody who already had access pays for it.
        if user_email and await check_share_access(assistant_id, user_email) == "editor":
            return assistant, "editor"
        logger.warning(
            f"Access denied: user {user_id} attempted to access PRIVATE assistant {assistant_id} owned by {assistant.owner_id}"
        )
        return None, None

    if assistant.visibility == "SHARED":
        if not user_email:
            logger.warning(f"Access denied: user_email required for SHARED assistant {assistant_id}")
            return None, None

        share_permission = await check_share_access(assistant_id, user_email)
        if not share_permission:
            logger.warning(
                f"Access denied: user {user_id} ({user_email}) attempted to access SHARED assistant {assistant_id} without share record"
            )
            return None, None
        return assistant, share_permission

    # PUBLIC: non-owners are viewers, unless the caller asked for their share
    # permission (the Designer load, which must agree with the write routes).
    if resolve_public_share and user_email:
        share_permission = await check_share_access(assistant_id, user_email)
        if share_permission:
            return assistant, share_permission
    return assistant, "viewer"


async def resolve_assistant_permission(
    assistant_id: str, user_id: str, user_email: Optional[str] = None
) -> Tuple[Optional[Assistant], Optional[str]]:
    """
    Resolve the requesting user's permission on an assistant.

    Unlike get_assistant_with_access_check (which gates on visibility), this
    helper resolves *any* permission the user has regardless of visibility —
    so an editor share on a PRIVATE assistant still resolves to "editor".
    Returns (assistant, permission) or (assistant, None) if the user has no
    permission, or (None, None) if the assistant doesn't exist.

    Used by write routes that need to gate on permission level (owner/editor)
    rather than visibility.
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    assistant = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)
    if not assistant:
        return None, None

    if is_project_harness(assistant):
        return assistant, await run_blocking(_project_harness_role, assistant, user_id, user_email)

    if is_personal_assistant(assistant):
        return assistant, _personal_assistant_permission(assistant, user_id)

    if assistant.owner_id == user_id:
        return assistant, "owner"

    if user_email:
        share_permission = await check_share_access(assistant_id, user_email)
        if share_permission:
            return assistant, share_permission

    return assistant, None


async def bump_last_used_at(assistant_id: str, throttle_hours: int = 24) -> bool:
    """Record that an assistant was used in chat, throttled to one write
    per `throttle_hours`.

    Drives the KB-sync inactivity guard (docs/specs/assistant-kb-sync.md
    §7.3). A conditional write keeps concurrent chat turns from stampeding:
    only the caller that actually advances the stale timestamp gets True —
    that winner is responsible for resuming any paused_inactive policies.
    Any user's use counts, not just the owner's. Never raises.
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        return False

    try:
        import boto3
        from botocore.exceptions import ClientError

        now_dt = datetime.now(timezone.utc)
        floor = to_iso(now_dt - timedelta(hours=throttle_hours))
        table = boto3.resource("dynamodb").Table(assistants_table)
        table.update_item(
            Key={"PK": f"AST#{assistant_id}", "SK": "METADATA"},
            UpdateExpression="SET lastUsedAt = :now",
            ExpressionAttributeValues={":now": to_iso(now_dt), ":floor": floor},
            ConditionExpression=(
                "attribute_exists(PK) AND (attribute_not_exists(lastUsedAt) OR lastUsedAt < :floor)"
            ),
        )
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False  # fresh enough, or assistant gone — nothing to do
        logger.warning(f"Failed to bump lastUsedAt for {assistant_id}: {e}")
        return False
    except Exception as e:
        logger.warning(f"Failed to bump lastUsedAt for {assistant_id}: {e}")
        return False


async def is_disabled_project_harness(assistant_id: str) -> bool:
    """True when ``assistant_id`` is a project harness and Projects are switched off.

    For callers that were just refused access and want to say why: while the kill
    switch is off, a harness refuses everyone (``_project_harness_role``), which is
    otherwise indistinguishable from not being a member.
    """
    from apis.shared.feature_flags import projects_enabled

    if projects_enabled():
        return False
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        return False
    assistant = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)
    return is_project_harness(assistant)


async def assistant_exists(assistant_id: str) -> bool:
    """
    Check if assistant exists (without access check)

    Args:
        assistant_id: Assistant identifier

    Returns:
        True if assistant exists, False otherwise
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    assistant = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)

    return assistant is not None



async def _get_assistant_cloud(assistant_id: str, owner_id: str, table_name: str) -> Optional[Assistant]:
    """
    Retrieve assistant from DynamoDB

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (for ownership verification)
        table_name: DynamoDB table name

    Returns:
        Assistant object if found and owned by user, None otherwise
    """
    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        response = await run_blocking(table.get_item, Key={"PK": f"AST#{assistant_id}", "SK": "METADATA"})

        if "Item" not in response:
            logger.info(f"Assistant {assistant_id} not found in DynamoDB")
            return None

        item = response["Item"]

        # Verify ownership
        if item.get("ownerId") != owner_id:
            logger.warning(f"Access denied: assistant {assistant_id} not owned by user {owner_id}")
            return None

        return Assistant.model_validate(from_ddb(item))

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        if error_code == "ResourceNotFoundException":
            logger.info(f"Table {table_name} not found")
        else:
            logger.error(f"Failed to retrieve assistant from DynamoDB: {error_code} - {e}")
        return None
    except Exception as e:
        logger.error(f"Failed to retrieve assistant from DynamoDB: {e}", exc_info=True)
        return None


async def _get_assistant_cloud_without_ownership_check(assistant_id: str, table_name: str) -> Optional[Assistant]:
    """
    Retrieve assistant from DynamoDB without ownership verification

    Args:
        assistant_id: Assistant identifier
        table_name: DynamoDB table name

    Returns:
        Assistant object if found, None if not found

    Raises:
        Exception: On DynamoDB errors (not ResourceNotFoundException)
    """
    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        response = await run_blocking(table.get_item, Key={"PK": f"AST#{assistant_id}", "SK": "METADATA"})

        if "Item" not in response:
            logger.info(f"Assistant {assistant_id} not found in DynamoDB")
            return None

        item = response["Item"]
        return Assistant.model_validate(from_ddb(item))

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        error_message = e.response.get("Error", {}).get("Message", str(e))

        if error_code == "ResourceNotFoundException":
            logger.info(f"Table {table_name} not found")
            return None
        else:
            # Don't suppress real errors like AccessDeniedException
            logger.error(f"DynamoDB error retrieving assistant {assistant_id}: {error_code} - {error_message}")
            raise Exception(f"DynamoDB error ({error_code}): {error_message}") from e
    except Exception as e:
        logger.error(f"Failed to retrieve assistant {assistant_id} from DynamoDB: {e}", exc_info=True)
        raise


async def update_assistant(
    assistant_id: str,
    owner_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
    instructions: Optional[str] = None,
    visibility: Optional[str] = None,
    tags: Optional[List[str]] = None,
    starters: Optional[List[str]] = None,
    emoji: Optional[str] = None,
    status: Optional[str] = None,
    image_url: Optional[str] = None,
    bindings: Optional[List[AgentBinding]] = None,
    model_settings: Optional[AgentModelConfig] = None,
    tagline: Optional[str] = None,
    show_citations: Optional[bool] = None,
    allow_document_download: Optional[bool] = None,
    response_strictness: Optional[ResponseStrictness] = None,
    voice_enabled: Optional[bool] = None,
    voice_instructions_only: Optional[bool] = None,
) -> Optional[Assistant]:
    """
    Update assistant fields (deep merge)

    Only provided fields are updated; existing fields are preserved.
    Note: vector_index_id is not user-configurable and cannot be updated via this method.

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (for ownership verification)
        name: Optional new name
        description: Optional new description
        instructions: Optional new instructions
        visibility: Optional new visibility
        tags: Optional new tags
        starters: Optional new conversation starters
        status: Optional new status
        image_url: Optional new image URL

    Returns:
        Updated Assistant object if found and updated, None otherwise
    """
    # Get existing assistant
    existing = await get_assistant(assistant_id, owner_id)

    if not existing:
        return None

    # Build update dict with only provided fields
    updates = {}
    if name is not None:
        updates["name"] = name
    if description is not None:
        updates["description"] = description
    if instructions is not None:
        updates["instructions"] = instructions
    if visibility is not None:
        updates["visibility"] = visibility
    if tags is not None:
        updates["tags"] = tags
    if starters is not None:
        updates["starters"] = starters
    if emoji is not None:
        updates["emoji"] = emoji
    if status is not None:
        updates["status"] = status
    if image_url is not None:
        updates["image_url"] = image_url
    # Phase 1: an explicit bindings list (incl. []) replaces the set; absent = untouched.
    # Clearing modelConfig to null via merge isn't supported yet (exclude_none) — R5.
    if bindings is not None:
        updates["bindings"] = bindings
    if model_settings is not None:
        updates["model_settings"] = model_settings
    if tagline is not None:
        updates["tagline"] = tagline
    # #111: explicit False persists (opt-out); None leaves the stored value untouched.
    if show_citations is not None:
        updates["show_citations"] = show_citations
    if allow_document_download is not None:
        updates["allow_document_download"] = allow_document_download
    # #112: None leaves the stored value untouched.
    if response_strictness is not None:
        updates["response_strictness"] = response_strictness
    # #625: None leaves the stored value untouched.
    if voice_enabled is not None:
        updates["voice_enabled"] = voice_enabled
    if voice_instructions_only is not None:
        updates["voice_instructions_only"] = voice_instructions_only

    # Always update the updated_at timestamp
    updates["updated_at"] = _get_current_timestamp()

    # Create updated assistant (merge with existing)
    existing_dict = existing.model_dump(by_alias=False)
    existing_dict.update(updates)

    updated_assistant = Assistant.model_validate(existing_dict)

    # Store updated assistant
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    await _update_assistant_cloud(updated_assistant, assistants_table)

    return updated_assistant


async def _update_assistant_cloud(assistant: Assistant, table_name: str) -> None:
    """
    Update assistant in DynamoDB

    Args:
        assistant: Updated assistant object
        table_name: DynamoDB table name
    """
    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        # Get existing assistant to check if status changed
        existing_response = table.get_item(Key={"PK": f"AST#{assistant.assistant_id}", "SK": "METADATA"})

        if "Item" not in existing_response:
            raise ValueError(f"Assistant {assistant.assistant_id} not found")

        existing_item = existing_response["Item"]
        old_status = existing_item.get("status")
        old_visibility = existing_item.get("visibility")
        status_changed = old_status != assistant.status
        visibility_changed = old_visibility != assistant.visibility

        # Build update expression
        update_parts = []
        expression_attribute_values = {}
        expression_attribute_names = {}

        # Fields that should never be updated (immutable or composite keys).
        #
        # GSI5_* and ``listing`` belong to the marketplace write path
        # (``assistants.listing_repository``) and must NOT be rewritten from here.
        # Reads hydrate ``Assistant`` (extra="allow") straight from the raw item, so the
        # index keys round-trip as extra model fields; without this guard a routine author
        # edit would re-write a stale GSI5 key onto a delisted agent and silently put it
        # back in the store. ``listing`` is excluded for the same reason in the other
        # direction: a stale in-memory copy must not clobber a concurrent review decision.
        #
        # GSI7_* belongs to the managed-KB migration write path
        # (``apis.shared.kb_backend.records``). Unlike GSI5, those keys live on a
        # separate item (``SK = KB#{app_kb_id}``) rather than on this METADATA item, so
        # this path cannot reach them today — the entry is here so the invariant "GSI
        # keys are never written from the generic update" holds uniformly, and a reader
        # does not have to know which index lives on which item to trust it.
        immutable_fields = {
            "PK", "SK",
            "GSI_PK", "GSI_SK", "GSI2_PK", "GSI2_SK", "GSI5_PK", "GSI5_SK",
            "GSI7_PK", "GSI7_SK",
            "assistantId", "createdAt", "ownerId",
            "listing", "kind", "projectId",
        }

        # Always update updatedAt
        update_parts.append("updatedAt = :updated_at")
        expression_attribute_values[":updated_at"] = assistant.updated_at

        # Update all fields from assistant model (excluding immutable fields).
        # to_ddb_safe converts any float in modelConfig.params / binding config to Decimal.
        assistant_dict = to_ddb_safe(assistant.model_dump(by_alias=True, exclude_none=True))

        # DynamoDB reserved keywords that need to be escaped
        reserved_keywords = {"status", "name", "data", "size", "type", "value"}

        for key, value in assistant_dict.items():
            # Skip immutable fields and composite keys
            if key in immutable_fields:
                continue

            # Skip updatedAt since we're already adding it explicitly above
            if key == "updatedAt":
                continue

            # Handle reserved words by using ExpressionAttributeNames
            if key in reserved_keywords:
                placeholder = f"#{key}"
                update_parts.append(f"{placeholder} = :{key}")
                expression_attribute_names[placeholder] = key
                expression_attribute_values[f":{key}"] = value
            else:
                update_parts.append(f"{key} = :{key}")
                expression_attribute_values[f":{key}"] = value

        # Update GSI_SK if status changed
        # Both GSI_SK and GSI2_SK use the same sort key pattern, so we can reuse the value
        if status_changed:
            gsi_sk_value = f"STATUS#{assistant.status}#CREATED#{assistant.created_at}"
            update_parts.append("GSI_SK = :gsi_sk")
            expression_attribute_values[":gsi_sk"] = gsi_sk_value
        else:
            # Status didn't change, reuse existing GSI_SK value
            gsi_sk_value = existing_item.get("GSI_SK")

        # Update GSI2 keys if status or visibility changed
        # Reuse GSI_SK value since both indexes use the same sort key pattern
        if status_changed or visibility_changed:
            update_parts.append("GSI2_PK = :gsi2_pk")
            update_parts.append("GSI2_SK = :gsi2_sk")  # Reuse the same value as GSI_SK
            expression_attribute_values[":gsi2_pk"] = f"VISIBILITY#{assistant.visibility}"
            expression_attribute_values[":gsi2_sk"] = gsi_sk_value

        update_expression = "SET " + ", ".join(update_parts)

        update_params = {
            "Key": {"PK": f"AST#{assistant.assistant_id}", "SK": "METADATA"},
            "UpdateExpression": update_expression,
            "ExpressionAttributeValues": expression_attribute_values,
            "ReturnValues": "NONE",
        }

        if expression_attribute_names:
            update_params["ExpressionAttributeNames"] = expression_attribute_names

        table.update_item(**update_params)

        logger.info(f"💾 Updated assistant {assistant.assistant_id} in DynamoDB table {table_name}")

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        logger.error(f"Failed to update assistant in DynamoDB: {error_code} - {e}")
        raise
    except Exception as e:
        logger.error(f"Failed to update assistant in DynamoDB: {e}")
        raise


async def list_user_assistants(
    owner_id: str,
    limit: Optional[int] = None,
    next_token: Optional[str] = None,
    include_drafts: bool = False,
    include_public: bool = False,
) -> Tuple[List[Assistant], Optional[str]]:
    """
    List assistants for a user with pagination support

    Args:
        owner_id: User identifier
        limit: Maximum number of assistants to return (optional)
        next_token: Pagination token for retrieving next page (optional)
        include_drafts: Whether to include draft assistants
        include_public: Deprecated/Ignored. Public assistants are no longer listed in a general index.

    Returns:
        Tuple of (list of Assistant objects, next_token if more assistants exist)
        Assistants are sorted by created_at descending (most recent first)
    """
    # Force include_public to False as the feature is removed
    include_public = False

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    return await _list_user_assistants_cloud(
        owner_id,
        table_name=assistants_table,
        limit=limit,
        next_token=next_token,
        include_drafts=include_drafts,
        include_public=include_public,
    )


def _apply_pagination(
    assistants: List[Assistant], limit: Optional[int] = None, next_token: Optional[str] = None
) -> Tuple[List[Assistant], Optional[str]]:
    """
    Apply pagination to a list of assistants

    Args:
        assistants: List of assistants (sorted by created_at descending)
        limit: Maximum number of assistants to return
        next_token: Pagination token (base64-encoded created_at timestamp)

    Returns:
        Tuple of (paginated assistants, next_token if more assistants exist)
    """
    start_index = 0

    # Decode next_token if provided
    if next_token:
        try:
            decoded = base64.b64decode(next_token).decode("utf-8")
            # Find first assistant with created_at < decoded timestamp
            for idx, assistant in enumerate(assistants):
                if assistant.created_at < decoded:
                    start_index = idx
                    break
            else:
                # No assistant found with timestamp < decoded, reached end
                start_index = len(assistants)
        except Exception as e:
            logger.warning(f"Invalid next_token: {e}, starting from beginning")
            start_index = 0

    # Apply start index
    paginated_assistants = assistants[start_index:]

    # Apply limit
    if limit and limit > 0:
        paginated_assistants = paginated_assistants[:limit]
        # Check if there are more assistants
        if start_index + limit < len(assistants):
            # Use created_at of last assistant as next token
            last_assistant = paginated_assistants[-1]
            next_token = base64.b64encode(last_assistant.created_at.encode("utf-8")).decode("utf-8")
        else:
            next_token = None
    else:
        next_token = None

    return paginated_assistants, next_token


async def _list_user_assistants_cloud(
    owner_id: str,
    table_name: str,
    limit: Optional[int] = None,
    next_token: Optional[str] = None,
    include_drafts: bool = False,
    include_public: bool = False,
) -> Tuple[List[Assistant], Optional[str]]:
    """
    List assistants for a user from DynamoDB with pagination

    Args:
        owner_id: User identifier
        table_name: DynamoDB table name
        limit: Maximum number of assistants to return (optional)
        next_token: Pagination token (optional)
        include_drafts: Whether to include draft assistants
        include_public: Ignored.

    Returns:
        Tuple of (list of Assistant objects, next_token if more exist)
    """
    try:
        import boto3
        from boto3.dynamodb.conditions import Key
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        # Build filter expression for status
        filter_parts = []
        expression_attribute_values = {}

        expression_attribute_names = {}

        if not include_drafts:
            filter_parts.append("#status <> :draft")
            expression_attribute_values[":draft"] = "DRAFT"
            expression_attribute_names["#status"] = "status"

        # A project's harness is owned by whoever created the project but belongs to the
        # project; it is reached through /projects, never through an agent list. A personal
        # assistant is reached through /assistant. Any ``kind`` is a hidden Agent.
        filter_parts.append("attribute_not_exists(#kind)")
        expression_attribute_names["#kind"] = "kind"

        # Parse pagination token
        owner_exclusive_start_key = None
        if next_token:
            try:
                decoded = base64.b64decode(next_token).decode("utf-8")
                token_data = json.loads(decoded)
                owner_exclusive_start_key = token_data.get("owner_key")
            except Exception as e:
                logger.warning(f"Invalid next_token: {e}, ignoring pagination")

        # Build base query parameters
        base_query_params = {
            "ScanIndexForward": False,  # Descending order (most recent first)
        }

        if limit and limit > 0:
            base_query_params["Limit"] = limit

        if filter_parts:
            base_query_params["FilterExpression"] = " AND ".join(filter_parts)
            base_query_params["ExpressionAttributeNames"] = expression_attribute_names
            if expression_attribute_values:
                base_query_params["ExpressionAttributeValues"] = expression_attribute_values

        # Query user's own assistants
        owner_query_params = {
            **base_query_params,
            "IndexName": "OwnerStatusIndex",
            "KeyConditionExpression": Key("GSI_PK").eq(f"OWNER#{owner_id}"),
        }

        if owner_exclusive_start_key:
            owner_query_params["ExclusiveStartKey"] = owner_exclusive_start_key

        owner_response = table.query(**owner_query_params)

        all_assistants = []
        for item in owner_response.get("Items", []):
            try:
                all_assistants.append(Assistant.model_validate(from_ddb(item)))
            except Exception as e:
                logger.warning(f"Failed to parse assistant item: {e}")
                continue

        owner_last_key = owner_response.get("LastEvaluatedKey")

        # Generate next_token from LastEvaluatedKeys
        next_page_token = None
        token_data = {}
        if owner_last_key:
            token_data["owner_key"] = owner_last_key

        if token_data:
            encoded = json.dumps(token_data)
            next_page_token = base64.b64encode(encoded.encode("utf-8")).decode("utf-8")

        logger.info(f"Listed {len(all_assistants)} assistants for user {owner_id}")
        return all_assistants, next_page_token

    except ClientError as e:
        # Already fail-soft for every ``ClientError``; the missing-index case is split out
        # only so the log names the index rather than leaving someone to decode a botocore
        # repr while a deploy is half-landed.
        if is_missing_index_error(e):
            log_missing_index("OwnerStatusIndex", "this user's own agents")
        else:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            logger.error(f"Failed to list user assistants from DynamoDB: {error_code} - {e}")
        return [], None
    except Exception as e:
        logger.error(f"Failed to list user assistants from DynamoDB: {e}", exc_info=True)
        return [], None


class AssistantListedError(Exception):
    """A hard delete refused because the Agent carries a marketplace listing (§5.2).

    Separate from returning ``False`` (which means "not found / not yours") because the
    caller has to tell these apart: one is a 404, the other is a 409 whose message names the
    way forward.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ProjectHarnessError(AssistantListedError):
    """An agent-level operation refused because the Agent is a project's harness.

    A subclass of ``AssistantListedError`` on purpose: both delete routes already map that
    to a 409 carrying ``message``, and "managed elsewhere, here is where" is the same shape
    of refusal.
    """


class PersonalAssistantError(ProjectHarnessError):
    """An agent-level operation refused because the Agent is a user's personal assistant.

    A subclass so every route that maps ``ProjectHarnessError`` to a 409 maps this too.
    """


PROJECT_HARNESS_DELETE_MESSAGE = (
    "This agent belongs to a project. Delete or archive the project instead."
)

# The project's settings routes are the harness's only write path, because each save
# there cuts a version (shared-projects §3.2): an edit through the agent routes would
# leave a gap in the project's instruction history.
PROJECT_HARNESS_EDIT_MESSAGE = (
    "This agent belongs to a project. Edit its instructions, model, tools and skills from the project."
)

# A personal assistant's instructions are its blueprint's, materialized (personal-assistants
# §4.2), and only ``/assistant`` writes it, so the Agent routes refuse it.
PERSONAL_ASSISTANT_EDIT_MESSAGE = "This is your personal assistant. Change it from your assistant's settings."
PERSONAL_ASSISTANT_DELETE_MESSAGE = "This is your personal assistant. Delete it from your assistant's settings."


def hidden_agent_edit_message(assistant: Optional[Assistant]) -> str:
    """Why an Agent route refuses to edit a hidden Agent, naming where it is edited instead."""
    return PERSONAL_ASSISTANT_EDIT_MESSAGE if is_personal_assistant(assistant) else PROJECT_HARNESS_EDIT_MESSAGE


def _refuse_hidden_delete(assistant: Optional[Assistant]) -> None:
    """Refuse an Agent-route delete of a harness or a personal copy, naming where it is deleted."""
    if is_personal_assistant(assistant):
        raise PersonalAssistantError(PERSONAL_ASSISTANT_DELETE_MESSAGE)
    if is_project_harness(assistant):
        raise ProjectHarnessError(PROJECT_HARNESS_DELETE_MESSAGE)


async def assert_deletable(assistant_id: str, owner_id: str) -> Optional[Assistant]:
    """Raise ``AssistantListedError`` if this Agent's listing forbids deletion (§5.2).

    Exists so a caller that does destructive work *before* the record delete can refuse
    up front. ``/assistants/{id}`` soft-deletes documents and removes sync policies first,
    so discovering the refusal at the record write would leave the Agent gutted and still
    in the store — worse than either outcome on its own.

    A project's harness is refused here too (``ProjectHarnessError``, a 409), for the same
    reason: ``delete_assistant`` refuses it, but only after the route has soft-deleted the
    project's files.

    Silent when the Agent is missing or not the caller's: that is the delete path's own 404,
    and pre-empting it here would turn "not found" into "not deletable". Returns the
    caller's Agent when it exists, so the route can act on it without a second read.
    """
    existing = await get_assistant(assistant_id, owner_id)
    if existing:
        _refuse_hidden_delete(existing)
        _assert_listing_allows_delete(existing)
    return existing


def _assert_listing_allows_delete(existing) -> None:
    """The §5.2 rule itself, so the guard and the delete cannot disagree."""
    listing = getattr(existing, "listing", None)
    state = getattr(listing, "state", None) if listing else None
    if state is None or state == "private":
        return
    # The message names the path forward rather than just refusing — an author who is told
    # "no" without being told "do this instead" files a ticket.
    #
    # ⚠️ Naming a path puts this string under the state machine's authority, and it drifted:
    # ``taken_down`` was told to "take it back to private" while ``ALLOWED_TRANSITIONS`` had
    # no ``taken_down → private`` edge, so the advice was for a door that did not exist.
    # ``test_every_refusal_names_a_transition_the_machine_allows`` now derives the claim from
    # the table, so the next divergence fails a test instead of reaching an author.
    nudge = (
        "Request withdrawal first, then delete it once an admin has removed it from the store."
        if state in ("published", "withdrawal_requested")
        else "Take it back to private first, then delete it."
    )
    raise AssistantListedError(
        f"This agent can't be deleted while it has a marketplace listing ({state}). {nudge}"
    )


async def delete_assistant(assistant_id: str, owner_id: str) -> bool:
    """
    Delete an assistant permanently (hard delete)

    ⚠️ **Refused while a listing exists** (version-snapshots §5.2). Ownership alone used to
    be enough, so an author could hard-delete an approved Agent straight out of the store —
    the same unilateral removal that ``withdrawal_requested`` exists to stop, except
    irreversible and taking the review history with it.

    What this earns is that **nothing live or pending is deleted out from under the store**:
    ``published`` refuses, ``withdrawal_requested`` refuses because a requested withdrawal is
    not a granted one, and ``in_review`` refuses because a reviewer is mid-decision. Only
    ``private`` (or no listing at all) may be deleted, and reaching ``private`` is an explicit
    act — so unpublication can never be a side effect of a delete.

    ⚠️ What it does **not** earn, despite an earlier claim here, is that an author cannot
    delete their way out of a takedown record. ``taken_down`` still refuses, but the author
    now walks ``taken_down → private`` and deletes — and before that edge existed they walked
    ``taken_down → in_review → private`` and deleted, which cost them one junk entry in the
    review queue and cost the record exactly nothing. The takedown note lives on the listing
    block, so it dies with the Agent either way. Making that survive needs a row that is not
    the Agent's own, not a missing edge in ``ALLOWED_TRANSITIONS``.

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (for ownership verification)

    Returns:
        True if deleted successfully, False if not found or not owned

    Raises:
        AssistantListedError: the Agent has a listing that is not ``private``
    """
    # Verify ownership first
    existing = await get_assistant(assistant_id, owner_id)

    if not existing:
        return False

    _refuse_hidden_delete(existing)

    _assert_listing_allows_delete(existing)

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    return await _delete_assistant_cloud(assistant_id, assistants_table)


async def delete_project_harness(assistant_id: str) -> bool:
    """Delete a project's harness record. For ``apis.shared.projects`` only.

    ``delete_assistant`` refuses a harness (a user must never delete one out from under
    its project), so the project service deletes through here: on a create that failed
    part-way, and on project purge. It removes what ``_delete_assistant_cloud`` removes
    (the record, its versions and reports). Documents and sync policies are the caller's:
    purge runs the same cleanup as ``DELETE /assistants`` first.

    Returns False if the record is absent; raises ``ValueError`` if it is not a harness,
    so a wrong id can never delete an ordinary agent.
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    existing = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)
    if existing is None:
        return False
    if not is_project_harness(existing):
        raise ValueError(f"Agent {assistant_id} is not a project harness")
    return await _delete_assistant_cloud(assistant_id, assistants_table)


async def rename_project_harness(
    assistant_id: str, *, name: Optional[str] = None, description: Optional[str] = None
) -> bool:
    """Carry a project's new name or description onto its harness. For ``apis.shared.projects`` only.

    The harness is created with the project's name and description, and the chat
    breadcrumb ("Agent: {name}") reads the harness, so a project rename that stopped
    at META left every task showing the old name. The agent routes refuse a harness
    edit (``PROJECT_HARNESS_EDIT_MESSAGE``), so the project is the only writer here,
    as it is for the harness's settings.

    Cuts no ``AgentVersion``: versions are the project's settings history
    (instructions, model, tools, skills), and a rename is none of those.

    Returns False if the record is absent; raises ``ValueError`` if it is not a harness.
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    existing = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)
    if existing is None:
        return False
    if not is_project_harness(existing):
        raise ValueError(f"Agent {assistant_id} is not a project harness")
    updated = await update_assistant(
        assistant_id=assistant_id, owner_id=existing.owner_id, name=name, description=description
    )
    return updated is not None


def _delete_share_rows(table, assistant_id: str) -> int:
    """Delete every ``SHARE#`` row under the Agent, all pages. Returns how many."""
    from boto3.dynamodb.conditions import Key

    deleted = 0
    kwargs = {
        "KeyConditionExpression": Key("PK").eq(f"AST#{assistant_id}") & Key("SK").begins_with("SHARE#"),
        "ProjectionExpression": "PK, SK",
    }
    with table.batch_writer() as batch:
        while True:
            response = table.query(**kwargs)
            for item in response.get("Items", []):
                batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
                deleted += 1
            if "LastEvaluatedKey" not in response:
                return deleted
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]


async def _delete_assistant_cloud(assistant_id: str, table_name: str) -> bool:
    """
    Delete assistant from DynamoDB

    Args:
        assistant_id: Assistant identifier
        table_name: DynamoDB table name

    Returns:
        True if deleted successfully, False otherwise
    """
    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(table_name)

        # Child rows first. Marketplace problem reports (D15) live under this same
        # partition precisely so they never outlive what they concern — and an orphaned
        # *open* report is worse than untidy: it keeps its sparse GSI6 key, so it would
        # sit in the admin queue forever pointing at an Agent nobody can open. Best
        # effort, because failing to tidy up must not make the Agent undeletable; the
        # queue projection flags a row whose Agent is gone so an admin can still clear it.
        try:
            from .reports import delete_reports_for_agent

            await delete_reports_for_agent(assistant_id)
        except Exception:
            logger.warning(
                f"Failed to delete reports for assistant {assistant_id}; "
                "the admin queue will show them as orphaned",
                exc_info=True,
            )

        # Version snapshots are child rows for the same reason, and were missed when they
        # shipped: without this a deleted Agent leaves its whole version history behind,
        # invisible but permanent. Invisible because a deletable Agent's listing is
        # ``private``, so its versions carry no store key — which is exactly why nothing
        # would ever surface the leak.
        try:
            from .version_repository import delete_versions_for_agent

            await delete_versions_for_agent(assistant_id)
        except Exception:
            logger.warning(
                f"Failed to delete versions for assistant {assistant_id}; "
                "the snapshots will be orphaned in the table",
                exc_info=True,
            )

        # Share rows too. Each carries a SharedWithIndex key, so a deleted Agent's shares
        # stayed in every recipient's "Shared with me" query for good (skipped there only
        # because the record is gone, at one wasted read each). Found 38 on one deleted
        # Agent in production.
        try:
            _delete_share_rows(table, assistant_id)
        except Exception:
            logger.warning(
                f"Failed to delete shares for assistant {assistant_id}; "
                "the share rows will be orphaned in the table",
                exc_info=True,
            )

        table.delete_item(Key={"PK": f"AST#{assistant_id}", "SK": "METADATA"})

        logger.info(f"🗑️ Deleted assistant {assistant_id} from DynamoDB table {table_name}")
        return True

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        if error_code == "ResourceNotFoundException":
            logger.warning(f"Assistant {assistant_id} not found in DynamoDB")
        else:
            logger.error(f"Failed to delete assistant from DynamoDB: {error_code} - {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to delete assistant from DynamoDB: {e}")
        return False


# ========== Share Management Functions ==========


async def share_assistant(
    assistant_id: str, owner_id: str, emails: List[str], permission: str = "viewer"
) -> bool:
    """
    Share an assistant with specified email addresses.

    Creates share records in DynamoDB for each email. Emails are normalized to lowercase.
    Only the owner can share their assistant.

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (must be the owner)
        emails: List of email addresses to share with
        permission: Permission level granted to each new share ("viewer" or "editor").
            Existing share records for the same email are overwritten with this value.

    Returns:
        True if shares were created successfully, False otherwise
    """
    if permission not in ("viewer", "editor"):
        logger.warning(f"Invalid permission '{permission}' for share_assistant; rejecting")
        return False

    # Verify ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    # A project's harness has no shares: who can use it is the project's membership.
    if not assistant or is_hidden_agent(assistant):
        logger.warning(f"Cannot share assistant {assistant_id}: not found or not owned by {owner_id}")
        return False

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Normalize emails to lowercase
        normalized_emails = [email.lower().strip() for email in emails if email.strip()]

        if not normalized_emails:
            logger.warning(f"No valid emails provided for sharing assistant {assistant_id}")
            return False

        # Create share records for each email
        for email in normalized_emails:
            try:
                table.put_item(
                    Item={
                        "PK": f"AST#{assistant_id}",
                        "SK": f"SHARE#{email}",
                        "GSI3_PK": f"SHARE#{email}",
                        "GSI3_SK": f"AST#{assistant_id}",
                        "assistantId": assistant_id,
                        "email": email,
                        "createdAt": _get_current_timestamp(),
                        "firstInteracted": False,
                        "permission": permission,
                    }
                )
                logger.info(f"Created share record ({permission}) for assistant {assistant_id} with {email}")
            except ClientError as e:
                logger.error(f"Failed to create share record for {email}: {e}")
                # Continue with other emails even if one fails

        return True

    except Exception as e:
        logger.error(f"Error sharing assistant {assistant_id}: {e}", exc_info=True)
        return False


async def update_share_permission(
    assistant_id: str, owner_id: str, email: str, permission: str
) -> bool:
    """
    Update the permission level of an existing share record.

    Only the owner can change share permissions. Returns False if the assistant
    is not owned by `owner_id`, the share record does not exist, or `permission`
    is invalid.

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (must be the owner)
        email: Email of the existing share to update (normalized lowercase)
        permission: New permission level ("viewer" or "editor")

    Returns:
        True on success, False otherwise
    """
    if permission not in ("viewer", "editor"):
        logger.warning(f"Invalid permission '{permission}' for update_share_permission")
        return False

    assistant = await get_assistant(assistant_id, owner_id)
    # A project's harness has no shares: who can use it is the project's membership.
    if not assistant or is_hidden_agent(assistant):
        logger.warning(
            f"Cannot update share permission on {assistant_id}: not found or not owned by {owner_id}"
        )
        return False

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    normalized_email = email.lower().strip()
    if not normalized_email:
        return False

    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        table.update_item(
            Key={"PK": f"AST#{assistant_id}", "SK": f"SHARE#{normalized_email}"},
            UpdateExpression="SET #perm = :perm",
            ExpressionAttributeNames={"#perm": "permission"},
            ExpressionAttributeValues={":perm": permission},
            ConditionExpression="attribute_exists(PK)",
        )
        logger.info(
            f"Updated share permission for assistant {assistant_id}, email {normalized_email} -> {permission}"
        )
        return True

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        if error_code == "ConditionalCheckFailedException":
            logger.warning(
                f"Share record not found: assistant={assistant_id}, email={normalized_email}"
            )
        else:
            logger.error(f"Failed to update share permission: {error_code} - {e}")
        return False
    except Exception as e:
        logger.error(f"Error updating share permission: {e}", exc_info=True)
        return False


async def unshare_assistant(assistant_id: str, owner_id: str, emails: List[str]) -> bool:
    """
    Remove shares from an assistant for specified email addresses.

    Deletes share records from DynamoDB. Only the owner can unshare.

    Args:
        assistant_id: Assistant identifier
        owner_id: User identifier (must be the owner)
        emails: List of email addresses to remove from shares

    Returns:
        True if shares were removed successfully, False otherwise
    """
    # Verify ownership first
    assistant = await get_assistant(assistant_id, owner_id)
    # A project's harness has no shares: who can use it is the project's membership.
    if not assistant or is_hidden_agent(assistant):
        logger.warning(f"Cannot unshare assistant {assistant_id}: not found or not owned by {owner_id}")
        return False

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Normalize emails to lowercase
        normalized_emails = [email.lower().strip() for email in emails if email.strip()]

        if not normalized_emails:
            logger.warning(f"No valid emails provided for unsharing assistant {assistant_id}")
            return False

        # Delete share records for each email
        for email in normalized_emails:
            try:
                table.delete_item(Key={"PK": f"AST#{assistant_id}", "SK": f"SHARE#{email}"})
                logger.info(f"Removed share record for assistant {assistant_id} with {email}")
            except ClientError as e:
                logger.error(f"Failed to delete share record for {email}: {e}")
                # Continue with other emails even if one fails

        return True

    except Exception as e:
        logger.error(f"Error unsharing assistant {assistant_id}: {e}", exc_info=True)
        return False


async def list_assistant_shares(assistant_id: str, owner_id: str) -> List[dict]:
    """
    List all share records (email + permission) for an assistant.

    Caller has already verified they're permitted to read the share list
    (owners and editors); we still verify the assistant exists.

    Args:
        assistant_id: Assistant identifier
        owner_id: True owner of the assistant — used to fetch the assistant.
            Pass the assistant's real ownerId (not the requesting user).

    Returns:
        List of dicts shaped like {"email": str, "permission": "viewer"|"editor"}.
        Missing `permission` on legacy records defaults to "viewer".
    """
    # Verify the assistant exists (and the supplied owner_id matches it)
    assistant = await get_assistant(assistant_id, owner_id)
    if not assistant:
        logger.warning(f"Cannot list shares for assistant {assistant_id}: not found or owner mismatch")
        return []

    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from boto3.dynamodb.conditions import Key
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Query all share records for this assistant
        response = table.query(
            KeyConditionExpression=Key("PK").eq(f"AST#{assistant_id}") & Key("SK").begins_with("SHARE#")
        )

        shares: List[dict] = []
        for item in response.get("Items", []):
            email = item.get("email")
            if not email:
                continue
            shares.append({"email": email, "permission": item.get("permission", "viewer")})

        logger.info(f"Found {len(shares)} shares for assistant {assistant_id}")
        return shares

    except ClientError as e:
        logger.error(f"Error listing shares for assistant {assistant_id}: {e}")
        return []
    except Exception as e:
        logger.error(f"Error listing shares for assistant {assistant_id}: {e}", exc_info=True)
        return []


async def check_share_access(assistant_id: str, user_email: str) -> Optional[str]:
    """
    Look up a user's share permission on an assistant.

    Args:
        assistant_id: Assistant identifier
        user_email: User's email address (will be normalized to lowercase)

    Returns:
        "viewer" or "editor" if the user has a share record, None otherwise.
        Legacy share records without a `permission` attribute resolve to "viewer".

    Raises:
        Exception: On DynamoDB errors (not ResourceNotFoundException)
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Normalize email
        normalized_email = user_email.lower().strip()

        # Check if share record exists
        response = await run_blocking(
            table.get_item, Key={"PK": f"AST#{assistant_id}", "SK": f"SHARE#{normalized_email}"}
        )

        item = response.get("Item")
        if not item:
            return None

        permission = item.get("permission", "viewer")
        if permission not in ("viewer", "editor"):
            # Defensive: unknown stored value -> treat as viewer
            return "viewer"
        return permission

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        error_message = e.response.get("Error", {}).get("Message", str(e))

        if error_code == "ResourceNotFoundException":
            logger.debug(f"Table {assistants_table} not found")
            return None
        else:
            # Don't suppress real errors like AccessDeniedException
            logger.error(f"DynamoDB error checking share access for {assistant_id}: {error_code} - {error_message}")
            raise Exception(f"DynamoDB error ({error_code}): {error_message}") from e
    except Exception as e:
        logger.error(f"Error checking share access for {assistant_id}: {e}", exc_info=True)
        raise


async def mark_share_as_interacted(assistant_id: str, user_email: str) -> bool:
    """
    Mark a share record as interacted (user has opened the assistant in chat).

    This is idempotent - safe to call multiple times. Once set to True, it stays True.

    Args:
        assistant_id: Assistant identifier
        user_email: User's email address (will be normalized to lowercase)

    Returns:
        True if updated successfully, False otherwise
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Normalize email
        normalized_email = user_email.lower().strip()

        # Update the share record to set firstInteracted = True
        # Use condition to only update if the record exists
        table.update_item(
            Key={"PK": f"AST#{assistant_id}", "SK": f"SHARE#{normalized_email}"},
            UpdateExpression="SET firstInteracted = :true",
            ExpressionAttributeValues={":true": True},
            # Condition: only update if share record exists
            ConditionExpression="attribute_exists(PK)",
        )

        logger.info(f"Marked share as interacted: assistant={assistant_id}, email={normalized_email}")
        return True

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "Unknown")
        if error_code == "ConditionalCheckFailedException":
            logger.debug(f"Share record not found for assistant {assistant_id}, email {normalized_email}")
        else:
            logger.error(f"Error marking share as interacted: {e}")
        return False
    except Exception as e:
        logger.error(f"Error marking share as interacted: {e}", exc_info=True)
        return False


async def list_shared_with_user(user_email: str) -> List[Assistant]:
    """
    List all assistants shared with a specific user email.

    Args:
        user_email: User's email address (will be normalized to lowercase)

    Returns:
        List of Assistant objects shared with this email
    """
    assistants_table = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not assistants_table:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    try:
        import boto3
        from boto3.dynamodb.conditions import Key
        from botocore.exceptions import ClientError

        dynamodb = boto3.resource("dynamodb")
        table = dynamodb.Table(assistants_table)

        # Normalize email
        normalized_email = user_email.lower().strip()

        # Query GSI3 for all assistants shared with this email
        response = table.query(IndexName="SharedWithIndex", KeyConditionExpression=Key("GSI3_PK").eq(f"SHARE#{normalized_email}"))

        assistants = []
        for item in response.get("Items", []):
            assistant_id = item.get("assistantId")
            first_interacted = item.get("firstInteracted", False)  # Default to False if not present
            share_permission = item.get("permission", "viewer")  # Legacy records default to viewer

            if assistant_id:
                # Get the full assistant metadata
                assistant = await _get_assistant_cloud_without_ownership_check(assistant_id, assistants_table)
                # A harness or a personal copy never has SHARE# rows; skipping it keeps a stray one inert.
                if assistant and not is_hidden_agent(assistant):
                    # Attach share metadata as dynamic attributes
                    assistant.first_interacted = first_interacted
                    assistant.user_permission = share_permission
                    assistants.append(assistant)

        logger.info(f"Found {len(assistants)} assistants shared with {normalized_email}")
        return assistants

    except ClientError as e:
        # The "not deployed yet" case used to be matched on ``ResourceNotFoundException``,
        # which real DynamoDB never raises for a missing *index* — it raises
        # ``ValidationException``, so that branch only ever fired under moto and the
        # intended debug-level path logged at ERROR in production instead.
        if is_missing_index_error(e):
            log_missing_index("SharedWithIndex", "agents shared with this user")
        else:
            logger.error(f"Error listing shared assistants: {e}")
        return []
    except Exception as e:
        logger.error(f"Error listing shared assistants: {e}", exc_info=True)
        return []
