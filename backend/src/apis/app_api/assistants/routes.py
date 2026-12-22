"""Assistants API routes

Provides endpoints for managing AI assistants (CRUD operations).
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from apis.app_api.agent_designer.services.binding_validation import (
    BindingValidationError,
    pin_imported_skills,
    validate_agent_write,
)
from apis.app_api.agent_designer.services.agent_deletion import delete_owned_agent
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.skills.script_reviews import record_binding_reviews
from apis.shared.skills.script_review_check import ScriptsUnreviewedError, require_script_reviews
from apis.shared.assistants.models import (
    AssistantResponse,
    AssistantSharesResponse,
    AssistantsListResponse,
    CreateAssistantDraftRequest,
    CreateAssistantRequest,
    ShareAssistantRequest,
    ShareEntry,
    UnshareAssistantRequest,
    UpdateAssistantRequest,
    UpdateSharePermissionRequest,
)
from apis.shared.assistants.service import (
    assistant_exists,
    create_assistant,
    create_assistant_draft,
    AssistantListedError,
    get_assistant_with_access_check,
    hidden_agent_edit_message,
    is_hidden_agent,
    list_assistant_shares,
    list_shared_with_user,
    list_user_assistants,
    resolve_assistant_permission,
    share_assistant,
    unshare_assistant,
    update_assistant,
    update_share_permission,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assistants", tags=["assistants"])


@router.post("/draft", response_model=AssistantResponse, response_model_exclude_none=True)
async def create_assistant_draft_endpoint(request: CreateAssistantDraftRequest, current_user: User = Depends(get_current_user_from_session)):
    """
    Create a draft assistant with auto-generated ID.

    This endpoint is used when the user clicks "Create New" to immediately
    generate an assistant ID that can be used for tagging documents before
    the assistant is fully configured.

    Requires JWT authentication. The assistant is created with status=DRAFT
    and minimal fields. Use PUT /assistants/{assistant_id} to complete it.

    Args:
        request: CreateAssistantDraftRequest with optional name
        current_user: Authenticated user from JWT token (injected by dependency)

    Returns:
        AssistantResponse with generated ID and status=DRAFT

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info(f"POST /assistants/draft - User: {user_id}, Name: {request.name}")

    try:
        # Create draft assistant
        assistant = await create_assistant_draft(owner_id=user_id, owner_name=current_user.name, name=request.name)

        # Convert to response model (excludes owner_id for privacy)
        assistant_dict = assistant.model_dump(by_alias=True, exclude={"ownerId"})
        return AssistantResponse.model_validate(assistant_dict)

    except Exception as e:
        logger.error(f"Error creating draft assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to create draft assistant: {str(e)}")


@router.post("", response_model=AssistantResponse, response_model_exclude_none=True)
async def create_assistant_endpoint(request: CreateAssistantRequest, current_user: User = Depends(get_current_user_from_session)):
    """
    Create a complete assistant with all required fields.

    This endpoint creates a fully configured assistant with status=COMPLETE.
    Most users will use POST /assistants/draft followed by PUT /assistants/{id}
    instead of this endpoint.

    Requires JWT authentication.

    Args:
        request: CreateAssistantRequest with all required fields
        current_user: Authenticated user from JWT token (injected by dependency)

    Returns:
        AssistantResponse with generated ID and status=COMPLETE

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info(f"POST /assistants - User: {user_id}, Name: {request.name}")

    # Design-time binding/model validation (D4/D5). Outside the try below so the
    # 4xx it raises isn't swallowed into a 500 by the generic handler.
    try:
        await validate_agent_write(
            current_user, bindings=request.bindings, model_settings=request.model_settings
        )
        bindings = await pin_imported_skills(current_user, request.bindings)
        await require_script_reviews(
            None, None, bindings, current_user.user_id,
            scripts_reviewed=request.scripts_reviewed, scripts_declined=request.scripts_declined,
        )
    except BindingValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    except ScriptsUnreviewedError as e:
        raise HTTPException(status_code=409, detail=e.detail())

    try:
        # Create complete assistant
        # Note: vector_index_id is automatically set from S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME env var
        assistant = await create_assistant(
            owner_id=user_id,
            owner_name=current_user.name,
            name=request.name,
            description=request.description,
            instructions=request.instructions,
            visibility=request.visibility,
            tags=request.tags,
            starters=request.starters,
            emoji=request.emoji,
            bindings=bindings,
            model_settings=request.model_settings,
            show_citations=request.show_citations,
            allow_document_download=request.allow_document_download,
            response_strictness=request.response_strictness,
            voice_enabled=request.voice_enabled,
            voice_instructions_only=request.voice_instructions_only,
        )
        if request.bindings is not None:
            await record_binding_reviews(
                assistant.assistant_id, None, assistant.bindings, current_user,
                scripts_reviewed=request.scripts_reviewed,
            )

        # Convert to response model (excludes owner_id for privacy)
        assistant_dict = assistant.model_dump(by_alias=True, exclude={"ownerId"})

        return AssistantResponse.model_validate(assistant_dict)

    except Exception as e:
        logger.error(f"Error creating assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to create assistant: {str(e)}")


@router.get("", response_model=AssistantsListResponse, response_model_exclude_none=True)
async def list_assistants_endpoint(
    limit: Optional[int] = Query(None, ge=1, le=1000, description="Maximum number of assistants to return"),
    next_token: Optional[str] = Query(None, description="Pagination token for retrieving the next page"),
    include_drafts: bool = Query(False, description="Include draft assistants"),
    include_public: bool = Query(False, description="Include public assistants (in addition to user's own)"),
    current_user: User = Depends(get_current_user_from_session),
):
    """
    List assistants for the authenticated user with pagination support.

    Requires JWT authentication. By default, returns only assistants belonging to the
    authenticated user, sorted by created_at descending (most recent first).

    When include_public=True, returns both the user's own assistants AND all public
    assistants (excluding those owned by the user to avoid duplicates).

    By default, excludes draft assistants. Use query parameters to include them.

    Args:
        limit: Maximum number of assistants to return (optional, 1-1000)
        next_token: Pagination token for retrieving next page (optional)
        include_drafts: Whether to include draft assistants (default: False)
        include_public: Whether to include public assistants (default: False)
        current_user: Authenticated user from JWT token (injected by dependency)

    Returns:
        AssistantsListResponse with paginated assistants and next_token if more exist

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("GET /assistants")

    try:
        # Retrieve assistants for the user with pagination
        assistants, next_page_token = await list_user_assistants(
            owner_id=user_id,
            limit=limit,
            next_token=next_token,
            include_drafts=include_drafts,
            include_public=include_public,
        )

        # Mark owned assistants with share metadata
        for assistant in assistants:
            assistant.is_shared_with_me = False
            assistant.first_interacted = None  # Not applicable for owned assistants
            assistant.user_permission = "owner"

        # Also get assistants shared with this user
        shared_assistants = await list_shared_with_user(current_user.email)

        # Filter out duplicates (assistants the user already owns)
        owned_assistant_ids = {a.assistant_id for a in assistants}
        unique_shared = [a for a in shared_assistants if a.assistant_id not in owned_assistant_ids]

        # Mark shared assistants with share metadata
        for assistant in unique_shared:
            assistant.is_shared_with_me = True
            # first_interacted and user_permission are already set by list_shared_with_user

        # Combine lists (user's own assistants first, then shared)
        all_assistants = assistants + unique_shared

        # Sort by created_at descending (most recent first)
        all_assistants.sort(key=lambda x: x.created_at, reverse=True)

        # Apply limit if specified (simple truncation for now - proper pagination would be more complex)
        if limit and limit > 0:
            all_assistants = all_assistants[:limit]
            # Note: next_token handling becomes complex with merged lists, so we'll set it to None
            # A more sophisticated implementation would handle pagination properly
            next_page_token = None if len(all_assistants) < limit else next_page_token

        # Convert to response models (excludes owner_id for privacy)
        assistant_responses = [
            AssistantResponse.model_validate(assistant.model_dump(by_alias=True, exclude={"ownerId"})) for assistant in all_assistants
        ]

        return AssistantsListResponse(assistants=assistant_responses, next_token=next_page_token)

    except Exception as e:
        logger.error(f"Error listing assistants: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to list assistants: {str(e)}")


@router.get("/{assistant_id}", response_model=AssistantResponse, response_model_exclude_none=True)
async def get_assistant_endpoint(assistant_id: str, current_user: User = Depends(get_current_user_from_session)):
    """
    Retrieve a specific assistant by ID with visibility-based access control.

    Requires JWT authentication. Access is controlled by assistant visibility:
    - PRIVATE: Only owner can access
    - PUBLIC: Anyone can access
    - SHARED: Owner or users with share records can access

    Args:
        assistant_id: Assistant identifier from URL path
        current_user: Authenticated user from JWT token (injected by dependency)

    Returns:
        AssistantResponse with assistant information

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if access denied (assistant exists but user lacks permission)
            - 404 if assistant not found
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("GET /assistants/{assistant_id}")

    try:
        # First check if assistant exists (without access check)
        exists = await assistant_exists(assistant_id)
        if not exists:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")

        # Assistant exists, now check access
        assistant, permission = await get_assistant_with_access_check(
            assistant_id=assistant_id, user_id=user_id, user_email=current_user.email,
            resolve_public_share=True,
        )

        if not assistant:
            # Assistant exists but access is denied
            raise HTTPException(status_code=403, detail=f"Access denied: You do not have permission to access this assistant")

        # Surface permission so the SPA can decide what to render (e.g. show edit form for editors)
        assistant.user_permission = permission

        # Convert to response model (excludes owner_id for privacy)
        assistant_dict = assistant.model_dump(by_alias=True, exclude={"ownerId"})
        return AssistantResponse.model_validate(assistant_dict)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to retrieve assistant: {str(e)}")


@router.put("/{assistant_id}", response_model=AssistantResponse, response_model_exclude_none=True)
async def update_assistant_endpoint(assistant_id: str, request: UpdateAssistantRequest, current_user: User = Depends(get_current_user_from_session)):
    """
    Update an assistant (deep merge).

    Requires JWT authentication. Owners and users with `editor` share permission
    can update the assistant. Only provided fields are updated; existing fields
    are preserved.

    Editors cannot change `visibility` — sharing is an ownership action and
    must be performed by the owner.

    Args:
        assistant_id: Assistant identifier from URL path
        request: UpdateAssistantRequest with fields to update (all optional)
        current_user: Authenticated user from session cookie (injected by dependency)

    Returns:
        AssistantResponse with updated assistant information

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user has no edit permission (viewer or no share)
            - 404 if assistant not found
            - 400 if an editor attempts to change visibility
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("PUT /assistants/{assistant_id}")

    try:
        # Resolve permission and gate
        assistant, permission = await resolve_assistant_permission(
            assistant_id=assistant_id, user_id=user_id, user_email=current_user.email
        )
        if not assistant:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")
        if permission not in ("owner", "editor"):
            raise HTTPException(
                status_code=403, detail="You do not have permission to edit this assistant"
            )

        # Editors cannot change visibility (sharing is an ownership action)
        if permission == "editor" and request.visibility is not None and request.visibility != assistant.visibility:
            raise HTTPException(
                status_code=400,
                detail="Only the owner can change assistant visibility",
            )
        # A project's harness is edited only through the project, which versions every save;
        # a personal assistant only through /assistant (personal-assistants §4.1).
        if is_hidden_agent(assistant):
            raise HTTPException(status_code=409, detail=hidden_agent_edit_message(assistant))

        # Design-time binding/model validation (D4/D5), after the auth gate above.
        try:
            await validate_agent_write(
                current_user,
                bindings=request.bindings,
                model_settings=request.model_settings,
                existing_bindings=assistant.bindings,
                existing_model_settings=assistant.model_settings,
            )
            bindings = await pin_imported_skills(
                current_user, request.bindings, assistant.bindings
            )
            await require_script_reviews(
                assistant_id, assistant.bindings, bindings, current_user.user_id,
                scripts_reviewed=request.scripts_reviewed, scripts_declined=request.scripts_declined,
            )
        except BindingValidationError as e:
            raise HTTPException(status_code=e.status_code, detail=e.message)
        except ScriptsUnreviewedError as e:
            raise HTTPException(status_code=409, detail=e.detail())

        # Mutation functions are keyed on the assistant's real owner_id, not the requester
        updated_assistant = await update_assistant(
            assistant_id=assistant_id,
            owner_id=assistant.owner_id,
            name=request.name,
            description=request.description,
            instructions=request.instructions,
            visibility=request.visibility,
            tags=request.tags,
            starters=request.starters,
            emoji=request.emoji,
            status=request.status,
            image_url=request.image_url,
            bindings=bindings,
            model_settings=request.model_settings,
            show_citations=request.show_citations,
            allow_document_download=request.allow_document_download,
            response_strictness=request.response_strictness,
            voice_enabled=request.voice_enabled,
            voice_instructions_only=request.voice_instructions_only,
        )

        if not updated_assistant:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")
        if request.bindings is not None:
            await record_binding_reviews(
                assistant_id, assistant.bindings, updated_assistant.bindings, current_user,
                scripts_reviewed=request.scripts_reviewed,
            )

        # Surface the requester's permission on the response so the SPA stays consistent
        updated_assistant.user_permission = permission

        # Convert to response model
        return AssistantResponse.model_validate(updated_assistant.model_dump(by_alias=True))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to update assistant: {str(e)}")


@router.delete("/{assistant_id}", status_code=204)
async def delete_assistant_endpoint(assistant_id: str, current_user: User = Depends(get_current_user_from_session)):
    """Delete an assistant and everything it owns (``agent_deletion.delete_owned_agent``)."""
    logger.info("DELETE /assistants/{assistant_id}")

    try:
        if not await delete_owned_agent(assistant_id, current_user.user_id):
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")
        return None

    except HTTPException:
        raise
    except AssistantListedError as e:
        # 409, not 400: the request is well-formed and the caller is allowed — the Agent is
        # simply in a state that forbids it, and the message says how to change that.
        raise HTTPException(status_code=409, detail=e.message)
    except Exception as e:
        logger.error(f"Error deleting assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to delete assistant: {str(e)}")


@router.post("/{assistant_id}/shares", response_model=AssistantSharesResponse)
async def share_assistant_endpoint(assistant_id: str, request: ShareAssistantRequest, current_user: User = Depends(get_current_user_from_session)):
    """
    Share an assistant with specified email addresses at a given permission level.

    Requires JWT authentication. Only the owner can share their assistant.
    Creates share records for each email address. Emails are normalized to lowercase.

    Args:
        assistant_id: Assistant identifier
        request: ShareAssistantRequest with emails and permission level
        current_user: Authenticated user from session cookie (injected by dependency)

    Returns:
        AssistantSharesResponse with updated list of shares (email + permission)

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 404 if assistant not found or not owned by user
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("POST /assistants/{assistant_id}/shares")

    try:
        # Share assistant with emails at the requested permission level
        success = await share_assistant(
            assistant_id=assistant_id,
            owner_id=user_id,
            emails=request.emails,
            permission=request.permission,
        )

        if not success:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")

        # Get updated share list
        shares = await list_assistant_shares(assistant_id, user_id)
        share_entries = [ShareEntry.model_validate(s) for s in shares]

        return AssistantSharesResponse(assistant_id=assistant_id, shared_with=share_entries)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error sharing assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to share assistant: {str(e)}")


@router.delete("/{assistant_id}/shares", response_model=AssistantSharesResponse)
async def unshare_assistant_endpoint(assistant_id: str, request: UnshareAssistantRequest, current_user: User = Depends(get_current_user_from_session)):
    """
    Remove shares from an assistant for specified email addresses.

    Requires JWT authentication. Only the owner can unshare their assistant.

    Args:
        assistant_id: Assistant identifier
        request: UnshareAssistantRequest with list of email addresses to remove
        current_user: Authenticated user from session cookie (injected by dependency)

    Returns:
        AssistantSharesResponse with updated list of shares (email + permission)

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 404 if assistant not found or not owned by user
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("DELETE /assistants/{assistant_id}/shares")

    try:
        success = await unshare_assistant(assistant_id=assistant_id, owner_id=user_id, emails=request.emails)

        if not success:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")

        shares = await list_assistant_shares(assistant_id, user_id)
        share_entries = [ShareEntry.model_validate(s) for s in shares]

        return AssistantSharesResponse(assistant_id=assistant_id, shared_with=share_entries)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error unsharing assistant: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to unshare assistant: {str(e)}")


@router.patch("/{assistant_id}/shares", response_model=AssistantSharesResponse)
async def update_share_permission_endpoint(
    assistant_id: str,
    request: UpdateSharePermissionRequest,
    current_user: User = Depends(get_current_user_from_session),
):
    """
    Update the permission level of an existing share on an assistant.

    Owner-only. Use this to upgrade a viewer to an editor (or downgrade) without
    removing and re-adding the share — preserving createdAt / firstInteracted.

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 404 if assistant not owned by user or share record does not exist
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("PATCH /assistants/{assistant_id}/shares")

    try:
        success = await update_share_permission(
            assistant_id=assistant_id,
            owner_id=user_id,
            email=request.email,
            permission=request.permission,
        )

        if not success:
            raise HTTPException(
                status_code=404,
                detail=f"Assistant or share record not found",
            )

        shares = await list_assistant_shares(assistant_id, user_id)
        share_entries = [ShareEntry.model_validate(s) for s in shares]

        return AssistantSharesResponse(assistant_id=assistant_id, shared_with=share_entries)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating share permission: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to update share permission: {str(e)}")


@router.get("/{assistant_id}/shares", response_model=AssistantSharesResponse)
async def get_assistant_shares_endpoint(assistant_id: str, current_user: User = Depends(get_current_user_from_session)):
    """
    Get list of share records for an assistant.

    Requires JWT authentication. Owners and editors can read the share list;
    editors see it read-only (PATCH/POST/DELETE remain owner-only).

    Args:
        assistant_id: Assistant identifier
        current_user: Authenticated user from session cookie (injected by dependency)

    Returns:
        AssistantSharesResponse with list of shares (email + permission)

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user has no edit/view-share permission
            - 404 if assistant not found
            - 500 if server error
    """
    user_id = current_user.user_id

    logger.info("GET /assistants/{assistant_id}/shares")

    try:
        # Resolve the caller's permission — owners and editors may read the share list
        assistant, permission = await resolve_assistant_permission(
            assistant_id=assistant_id, user_id=user_id, user_email=current_user.email
        )
        if not assistant:
            raise HTTPException(status_code=404, detail=f"Assistant not found: {assistant_id}")
        if permission not in ("owner", "editor"):
            raise HTTPException(
                status_code=403, detail="You do not have permission to view shares for this assistant"
            )

        # list_assistant_shares accepts the assistant's real owner_id as a guard
        shares = await list_assistant_shares(assistant_id, assistant.owner_id)
        share_entries = [ShareEntry.model_validate(s) for s in shares]

        return AssistantSharesResponse(assistant_id=assistant_id, shared_with=share_entries)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting assistant shares: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to get assistant shares: {str(e)}")
