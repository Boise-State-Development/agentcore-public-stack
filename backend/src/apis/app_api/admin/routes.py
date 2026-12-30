"""Admin API routes

Provides privileged endpoints for administrative operations.
Requires admin role (Admin or SuperAdmin) via JWT token.
"""

from fastapi import APIRouter, File, HTTPException, Depends, Query, UploadFile, status
from typing import List, Literal, Optional
import logging
import os
import re
import boto3
from botocore.exceptions import BotoCoreError

from .models import (
    BedrockModelsResponse,
    FoundationModelSummary,
    GeminiModelsResponse,
    GeminiModelSummary,
    OpenAIModelsResponse,
    OpenAIModelSummary,
    MantleModelsResponse,
    MantleModelSummary,
    ManagedModelIconResponse,
    ManagedModelOrderRequest,
    ManagedModelsListResponse,
)
from apis.shared.models.models import (
    ManagedModelCreate,
    ManagedModelUpdate,
    ManagedModel,
    ModelRoleAssignment,
)
from apis.shared.auth import User, require_admin_scope
from apis.shared.feature_flags import (
    announcements_enabled,
    projects_enabled,
    skills_enabled,
    user_grants_enabled,
)
from apis.shared.models.managed_models import (
    create_managed_model,
    get_managed_model,
    list_managed_models,
    update_managed_model,
    delete_managed_model,
    list_all_managed_models,
    reorder_managed_models,
)
from apis.shared.models.retirement import validate_lifecycle
from apis.shared.models.data_handling import (
    ENABLE_ACKNOWLEDGEMENT_REQUIRED,
    DataHandling,
    enable_needs_acknowledgement,
    resolve_data_handling,
    validate_data_handling,
)
from apis.shared.audit.models import TARGET_MANAGED_MODEL, AuditAction
from apis.shared.audit.service import get_audit_service
from .services.model_icons import (
    ModelIconError,
    remove_model_icon,
    upload_model_icon,
)
from .services.model_roles import get_model_role_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

# Every route in this package is guarded by this one scope, so the
# permission boundary is the package boundary. Enforced by
# tests/architecture/test_admin_scope_coverage.py.
require_models_admin = require_admin_scope("admin.models")





# AWS Bedrock's accepted shape for byProvider — alphanumerics, hyphens, and
# spaces, 1-63 chars. Validating client-side keeps obviously-malformed input
# (HTML, control chars, oversized strings) from reaching the AWS API at all.
_BEDROCK_PROVIDER_RE = re.compile(r"^[A-Za-z0-9 -]{1,63}$")


@router.get("/bedrock/models", response_model=BedrockModelsResponse)
async def list_bedrock_models(
    by_provider: Optional[str] = Query(
        None,
        regex=_BEDROCK_PROVIDER_RE.pattern,
        description="Filter by provider name (e.g., 'Anthropic', 'Amazon')",
    ),
    by_output_modality: Optional[
        Literal["SPEECH", "TEXT", "EMBEDDING", "VIDEO", "IMAGE"]
    ] = Query(None, description="Filter by output modality"),
    by_inference_type: Optional[
        Literal[
            "INFERENCE_PROFILE",
            "ON_DEMAND",
            "MODEL_GATEWAY",
            "PROVISIONED",
            "PROVISIONED_THROUGHPUT",
        ]
    ] = Query(None, description="Filter by inference type"),
    by_customization_type: Optional[
        Literal[
            "REINFORCEMENT_FINE_TUNING",
            "DISTILLATION",
            "PREFERENCE_FINE_TUNING",
            "CONTINUED_PRE_TRAINING",
            "FINE_TUNING",
        ]
    ] = Query(None, description="Filter by customization type"),
    max_results: Optional[int] = Query(None, ge=1, le=1000, description="Maximum number of models to return (client-side limit)"),
    admin_user: User = Depends(require_models_admin),
):
    """
    List available AWS Bedrock foundation models (admin only).

    This endpoint queries AWS Bedrock to retrieve information about available
    foundation models, including their capabilities, providers, and configurations.

    Note: The AWS Bedrock API doesn't support pagination or maxResults parameters.
    All filtering is done server-side via query parameters. Client-side limiting
    can be applied using the max_results parameter.

    Args:
        by_provider: Optional filter by provider name
        by_output_modality: Optional filter by output modality
        by_inference_type: Optional filter by inference type
        by_customization_type: Optional filter by customization type
        max_results: Optional client-side limit on number of models to return
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        BedrockModelsResponse with list of foundation models

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 500 if AWS API error or server error
    """
    logger.info("Admin listing Bedrock foundation models")

    try:
        # Initialize Bedrock control plane client (not bedrock-runtime)
        bedrock_region = os.environ.get('AWS_REGION', 'us-east-1')
        bedrock_client = boto3.client('bedrock', region_name=bedrock_region)

        # Build request parameters (only supported parameters)
        request_params = {}

        # Add optional filters (only these are supported by the API)
        if by_provider:
            request_params['byProvider'] = by_provider
        if by_output_modality:
            request_params['byOutputModality'] = by_output_modality
        if by_inference_type:
            request_params['byInferenceType'] = by_inference_type
        if by_customization_type:
            request_params['byCustomizationType'] = by_customization_type

        # Call AWS Bedrock API
        logger.debug("Calling list_foundation_models")
        response = bedrock_client.list_foundation_models(**request_params)

        # Transform AWS response to our response model
        all_models = response.get('modelSummaries', [])
        
        # Apply client-side limiting if requested
        if max_results and len(all_models) > max_results:
            all_models = all_models[:max_results]
            logger.debug("Limited results to max_results models (client-side)")

        model_summaries = []
        for model in all_models:
            # Extract modelLifecycle status - it can be a dict with 'status' key or a string
            model_lifecycle = model.get('modelLifecycle')
            if isinstance(model_lifecycle, dict):
                model_lifecycle = model_lifecycle.get('status')

            model_summaries.append(
                FoundationModelSummary(
                    modelId=model.get('modelId', ''),
                    modelName=model.get('modelName', ''),
                    providerName=model.get('providerName', ''),
                    inputModalities=model.get('inputModalities', []),
                    outputModalities=model.get('outputModalities', []),
                    responseStreamingSupported=model.get('responseStreamingSupported', False),
                    customizationsSupported=model.get('customizationsSupported', []),
                    inferenceTypesSupported=model.get('inferenceTypesSupported', []),
                    modelLifecycle=model_lifecycle,
                )
            )

        # Sort models by ID in reverse order (newest versions typically have higher version numbers/dates)
        model_summaries.sort(key=lambda m: m.model_id, reverse=True)

        logger.info("✅ Retrieved Bedrock foundation models")

        return BedrockModelsResponse(
            models=model_summaries,
            nextToken=None,  # API doesn't support pagination
            totalCount=len(model_summaries),
        )

    except HTTPException:
        raise
    except BotoCoreError:
        # Connectivity / config error talking to AWS. Generic 502;
        # full traceback is logged by the global handler chain.
        logger.error("Boto3 error calling Bedrock API", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Upstream service error.",
        )
    # ClientError is intentionally not caught here — the app-wide
    # ``register_aws_client_error_handler`` maps ValidationException-class
    # codes to a generic 400 and other ClientErrors to a generic 502
    # without echoing the AWS message back. Catching here would re-surface
    # the AWS message, the user input, and AWS-internal pattern detail.


@router.get("/gemini/models", response_model=GeminiModelsResponse)
async def list_gemini_models(
    max_results: Optional[int] = Query(None, ge=1, le=1000, description="Maximum number of models to return"),
    admin_user: User = Depends(require_models_admin),
):
    """
    List available Google Gemini models (admin only).

    This endpoint uses the Google AI Python SDK to retrieve information about available
    Gemini models, including their capabilities, token limits, and supported methods.

    Args:
        max_results: Optional limit on number of models to return
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        GeminiModelsResponse with list of Gemini models

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 500 if Google API error or server error
    """
    logger.info("Admin listing Gemini models")

    try:
        # Check if Google API key is configured
        # Try both GOOGLE_API_KEY and GOOGLE_GEMINI_API_KEY for compatibility
        google_api_key = os.environ.get('GOOGLE_API_KEY') or os.environ.get('GOOGLE_GEMINI_API_KEY')
        if not google_api_key:
            logger.error(
                "External Gemini provider not configured "
                "(set GOOGLE_API_KEY or GOOGLE_GEMINI_API_KEY)"
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="External model provider not configured.",
            )

        # Import Google AI SDK
        try:
            from google import genai
        except ImportError:
            logger.error("Google GenAI SDK not installed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Google GenAI SDK not installed. Please install google-genai package."
            )

        # Initialize Gemini client
        client = genai.Client(api_key=google_api_key)

        # List available models
        logger.debug("Fetching Gemini models from Google API")
        all_models = []

        for model in client.models.list():
            # Extract model information according to Gemini API response structure
            # Note: The API returns camelCase properties (e.g., displayName, inputTokenLimit)
            # The SDK may expose these properties directly or convert them to snake_case

            # Get supportedGenerationMethods - try both naming conventions
            # According to API docs, this array includes: generateContent, countTokens, createCachedContent, batchGenerateContent
            # Note: streamGenerateContent is NOT listed but is available via SDK's generate_content_stream()
            supported_methods = getattr(model, 'supportedGenerationMethods', None)
            if supported_methods is None:
                supported_methods = getattr(model, 'supported_generation_methods', [])

            model_data = GeminiModelSummary(
                name=model.name,
                baseModelId=getattr(model, 'baseModelId', getattr(model, 'base_model_id', None)),
                version=getattr(model, 'version', None),
                displayName=getattr(model, 'displayName', getattr(model, 'display_name', model.name)),
                description=getattr(model, 'description', None),
                inputTokenLimit=getattr(model, 'inputTokenLimit', getattr(model, 'input_token_limit', None)),
                outputTokenLimit=getattr(model, 'outputTokenLimit', getattr(model, 'output_token_limit', None)),
                supportedGenerationMethods=supported_methods if supported_methods else [],
                thinking=getattr(model, 'thinking', None),
                temperature=getattr(model, 'temperature', None),
                maxTemperature=getattr(model, 'maxTemperature', getattr(model, 'max_temperature', None)),
                topP=getattr(model, 'topP', getattr(model, 'top_p', None)),
                topK=getattr(model, 'topK', getattr(model, 'top_k', None)),
            )
            all_models.append(model_data)

        # Sort models by name in reverse order (newest versions typically have higher version numbers)
        all_models.sort(key=lambda m: m.name, reverse=True)

        # Apply client-side limiting if requested
        if max_results and len(all_models) > max_results:
            all_models = all_models[:max_results]
            logger.debug("Limited results to max_results models")

        logger.info("✅ Retrieved Gemini models")

        return GeminiModelsResponse(
            models=all_models,
            totalCount=len(all_models),
        )

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        logger.error("Unexpected error listing Gemini models", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching Gemini models: {str(e)}"
        )


@router.get("/openai/models", response_model=OpenAIModelsResponse)
async def list_openai_models(
    max_results: Optional[int] = Query(None, ge=1, le=1000, description="Maximum number of models to return"),
    admin_user: User = Depends(require_models_admin),
):
    """
    List available OpenAI models (admin only).

    This endpoint uses the OpenAI Python SDK to retrieve information about available
    models from OpenAI's API.

    Note: The OpenAI list models endpoint provides limited information compared to
    Bedrock and Gemini APIs. For more detailed model specifications, see:
    https://platform.openai.com/docs/models/compare

    Args:
        max_results: Optional limit on number of models to return
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        OpenAIModelsResponse with list of OpenAI models

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 500 if OpenAI API error or server error
    """
    logger.info("Admin listing OpenAI models")

    try:
        # Check if OpenAI API key is configured
        openai_api_key = os.environ.get('OPENAI_API_KEY')
        if not openai_api_key:
            logger.error(
                "External OpenAI provider not configured (set OPENAI_API_KEY)"
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="External model provider not configured.",
            )

        # Import OpenAI SDK
        try:
            from openai import OpenAI
        except ImportError:
            logger.error("OpenAI SDK not installed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="OpenAI SDK not installed. Please install openai package."
            )

        # Initialize OpenAI client
        client = OpenAI(api_key=openai_api_key)

        # List available models
        logger.debug("Fetching OpenAI models from OpenAI API")
        all_models = []

        response = client.models.list()
        for model in response.data:
            model_data = OpenAIModelSummary(
                id=model.id,
                created=model.created,
                ownedBy=model.owned_by,
                object=model.object,
            )
            all_models.append(model_data)

        # Sort models by creation date (newest first), then by ID for consistency
        all_models.sort(key=lambda m: (-(m.created or 0), m.id))

        # Apply client-side limiting if requested
        if max_results and len(all_models) > max_results:
            all_models = all_models[:max_results]
            logger.debug("Limited results to max_results models")

        logger.info("✅ Retrieved OpenAI models")

        return OpenAIModelsResponse(
            models=all_models,
            totalCount=len(all_models),
        )

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        logger.error("Unexpected error listing OpenAI models", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching OpenAI models: {str(e)}"
        )


@router.get("/mantle/models", response_model=MantleModelsResponse)
async def list_mantle_models(
    region: Optional[str] = Query(None, description="AWS region to query (defaults to the service region)"),
    max_results: Optional[int] = Query(None, ge=1, le=1000, description="Maximum number of models to return"),
    admin_user: User = Depends(require_models_admin),
):
    """
    List available Amazon Bedrock Mantle models (admin only).

    Bedrock Mantle is AWS's OpenAI-compatible inference surface for
    Bedrock-hosted models. Discovery is the standard OpenAI `GET /v1/models`
    against `https://bedrock-mantle.<region>.api.aws/v1`, authenticated with
    a short-term bearer token minted from this service's IAM credentials
    (requires `bedrock:CallWithBearerToken`). The roster is regional, so the
    optional `region` filter lets admins browse other regions.

    Args:
        region: Optional AWS region override (defaults to AWS_REGION)
        max_results: Optional limit on number of models to return
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        MantleModelsResponse with the models available in the region

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 500 if token minting or the Mantle API call fails
    """
    logger.info("Admin listing Bedrock Mantle models")

    try:
        from apis.shared.bedrock import (
            generate_bedrock_bearer_token,
            get_mantle_base_url,
        )

        # Import OpenAI SDK (Mantle speaks the OpenAI wire protocol)
        try:
            from openai import OpenAI
        except ImportError:
            logger.error("OpenAI SDK not installed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="OpenAI SDK not installed. Please install openai package."
            )

        resolved_region = region or os.environ.get('AWS_REGION', 'us-east-1')
        base_url = get_mantle_base_url(resolved_region)
        bearer_token = generate_bedrock_bearer_token(resolved_region)

        client = OpenAI(base_url=base_url, api_key=bearer_token)

        logger.debug("Fetching Mantle models")
        all_models = []
        response = client.models.list()
        for model in response.data:
            all_models.append(
                MantleModelSummary(
                    id=model.id,
                    created=getattr(model, 'created', None),
                    ownedBy=getattr(model, 'owned_by', '') or '',
                    object=getattr(model, 'object', None),
                )
            )

        # Sort by id for a stable roster (Mantle ids are provider-prefixed,
        # so this groups models by upstream provider).
        all_models.sort(key=lambda m: m.id)

        if max_results and len(all_models) > max_results:
            all_models = all_models[:max_results]
            logger.debug("Limited results to max_results models")

        logger.info("✅ Retrieved Bedrock Mantle models")

        return MantleModelsResponse(
            models=all_models,
            region=resolved_region,
            totalCount=len(all_models),
        )

    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except ValueError as e:
        # Credential resolution failure from the token generator
        logger.error("Failed to mint Bedrock bearer token", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error minting Bedrock bearer token: {str(e)}"
        )
    except Exception as e:
        logger.error("Unexpected error listing Mantle models", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching Bedrock Mantle models: {str(e)}"
        )


# =============================================================================
# Enabled Models Endpoints (Model Management)
# =============================================================================

@router.get("/managed-models", response_model=ManagedModelsListResponse)
async def list_managed_models_endpoint(
    admin_user: User = Depends(require_models_admin),
):
    """
    List all enabled models (admin only).

    This endpoint returns all models that have been enabled for use in the system,
    regardless of role restrictions. Use GET /models for user-facing endpoint
    with role-based filtering.

    Args:
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        ManagedModelsListResponse with list of all enabled models

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 500 if server error
    """
    logger.info("Admin listing all enabled models")

    try:
        models = await list_managed_models(user_roles=None)  # None = no role filtering

        # Derive each model's role access from the AppRole records (one role query
        # for the whole catalog), so the admin list reflects real grants.
        await get_model_role_service().hydrate_model_roles(models)

        # Convert ManagedModel instances to dicts for Pydantic v2 validation
        models_dict = [model.model_dump(by_alias=True) for model in models]

        return ManagedModelsListResponse(
            models=models_dict,
            total_count=len(models),
        )

    except Exception as e:
        logger.error("Unexpected error listing enabled models", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error listing enabled models: {str(e)}"
        )


# Declared ahead of PUT /managed-models/{model_id}: routes match in order, and
# that one would otherwise take "order" as a model id.
@router.put("/managed-models/order", response_model=ManagedModelsListResponse)
async def reorder_managed_models_endpoint(
    order: ManagedModelOrderRequest,
    admin_user: User = Depends(require_models_admin),
):
    """
    Set the catalog order (admin only).

    The order is what both the admin list and the chat model picker show.
    Takes every managed model's record id exactly once, first to last.

    Returns:
        ManagedModelsListResponse with the full catalog in its new order

    Raises:
        HTTPException:
            - 409 if the ids aren't exactly the current catalog (reload and retry)
            - 500 if server error
    """
    logger.info("Admin reordering managed models")

    try:
        models = await reorder_managed_models(order.model_ids)
        await get_model_role_service().hydrate_model_roles(models)

        return ManagedModelsListResponse(
            models=[model.model_dump(by_alias=True) for model in models],
            total_count=len(models),
        )

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except Exception as e:
        logger.error("Unexpected error reordering managed models", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error reordering managed models: {str(e)}"
        )


def _record_provider_review_enabled(admin_user: User, model: ManagedModel, before: dict) -> None:
    """Audit a write that put a provider_review model in users' reach."""
    get_audit_service().record(
        action=AuditAction.MANAGED_MODEL_PROVIDER_REVIEW_ENABLED,
        actor=admin_user,
        target_id=model.id,
        target_type=TARGET_MANAGED_MODEL,
        changes=["enabled", "dataHandling"],
        before=before,
        after={
            "modelId": model.model_id,
            "enabled": model.enabled,
            "dataHandling": model.effective_data_handling.value,
            "noticeDigest": model.data_handling_notice_digest,
        },
    )


@router.post("/managed-models", response_model=ManagedModel, status_code=status.HTTP_201_CREATED)
async def create_managed_model_endpoint(
    model_data: ManagedModelCreate,
    admin_user: User = Depends(require_models_admin),
):
    """
    Create a new enabled model (admin only).

    This endpoint allows admins to add new models to the system and configure
    which roles have access to them.

    Args:
        model_data: Model creation data
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        ManagedModel: Created model with ID and timestamps

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 400 if model with same modelId already exists
            - 500 if server error
    """
    logger.info("Admin creating enabled model")

    try:
        catalog = await list_all_managed_models()
        validate_lifecycle(
            model_id=model_data.model_id,
            status=model_data.status,
            replaced_by=model_data.replaced_by,
            is_default=model_data.is_default,
            catalog=catalog,
        )
        handling = resolve_data_handling(model_data.model_id, model_data.data_handling)
        validate_data_handling(
            model_id=model_data.model_id,
            data_handling=handling,
            is_default=model_data.is_default,
            replaced_by=model_data.replaced_by,
            catalog=catalog,
        )
        needs_ack = enable_needs_acknowledgement(
            before_enabled=False,
            before_handling=DataHandling.STANDARD,
            after_enabled=model_data.enabled,
            after_handling=handling,
        )
        if needs_ack and not model_data.acknowledge_data_handling:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ENABLE_ACKNOWLEDGEMENT_REQUIRED)

        model = await create_managed_model(model_data)
        if needs_ack:
            _record_provider_review_enabled(admin_user, model, before={})

        # Grant the model to the requested roles. This is the write that actually
        # controls access — the role record is the source of truth — after which
        # we derive the role fields back onto the response.
        role_service = get_model_role_service()
        await role_service.set_roles_for_model(
            model.model_id, model_data.allowed_app_roles, admin_user
        )
        await role_service.hydrate_model_roles([model])

        return model

    except HTTPException:
        raise
    except ValueError as e:
        # Model already exists, or an unknown AppRole was named
        logger.warning("Model creation failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        logger.error("Unexpected error creating enabled model", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error creating enabled model: {str(e)}"
        )


@router.get("/managed-models/{model_id}", response_model=ManagedModel)
async def get_managed_model_endpoint(
    model_id: str,
    admin_user: User = Depends(require_models_admin),
):
    """
    Get a specific enabled model by ID (admin only).

    Args:
        model_id: Model identifier
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        ManagedModel: Model details

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 404 if model not found
            - 500 if server error
    """
    logger.info("Admin requesting enabled model")

    try:
        model = await get_managed_model(model_id)

        if not model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model with ID '{model_id}' not found"
            )

        # Derive role access from the AppRole records so the edit form shows the
        # grants that are actually in effect.
        await get_model_role_service().hydrate_model_roles([model])

        return model

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error getting enabled model", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting enabled model: {str(e)}"
        )


@router.put("/managed-models/{model_id}", response_model=ManagedModel)
async def update_managed_model_endpoint(
    model_id: str,
    updates: ManagedModelUpdate,
    admin_user: User = Depends(require_models_admin),
):
    """
    Update an enabled model (admin only).

    This endpoint allows admins to update model configuration, including
    pricing, role access, and enabled status.

    Args:
        model_id: Model identifier
        updates: Fields to update
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        ManagedModel: Updated model

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 404 if model not found
            - 500 if server error
    """
    logger.info("Admin updating enabled model")

    try:
        # Capture the provider model id before the update: roles key their grants
        # on it, so a rename has to move those grants rather than orphan them.
        existing = await get_managed_model(model_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model with ID '{model_id}' not found"
            )
        previous_model_id = existing.model_id

        # Validate the lifecycle fields against the row as it will be after the
        # write: a PATCH that only flips status must still meet the replacedBy
        # rules, and '' on replacedBy means "clear it".
        catalog = await list_all_managed_models()
        validate_lifecycle(
            model_id=updates.model_id or existing.model_id,
            status=updates.status if updates.status is not None else existing.status,
            replaced_by=(
                (updates.replaced_by or None)
                if updates.replaced_by is not None
                else existing.replaced_by
            ),
            is_default=updates.is_default if updates.is_default is not None else existing.is_default,
            catalog=catalog,
        )
        final_model_id = updates.model_id or existing.model_id
        handling = resolve_data_handling(
            final_model_id,
            updates.data_handling if updates.data_handling is not None else existing.data_handling,
        )
        validate_data_handling(
            model_id=final_model_id,
            data_handling=handling,
            is_default=updates.is_default if updates.is_default is not None else existing.is_default,
            replaced_by=(
                (updates.replaced_by or None)
                if updates.replaced_by is not None
                else existing.replaced_by
            ),
            catalog=catalog,
        )
        needs_ack = enable_needs_acknowledgement(
            before_enabled=existing.enabled,
            before_handling=existing.effective_data_handling,
            after_enabled=updates.enabled if updates.enabled is not None else existing.enabled,
            after_handling=handling,
        )
        if needs_ack and not updates.acknowledge_data_handling:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ENABLE_ACKNOWLEDGEMENT_REQUIRED)

        model = await update_managed_model(model_id, updates)

        if not model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model with ID '{model_id}' not found"
            )

        role_service = get_model_role_service()

        # `None` means the caller didn't touch role access — but a rename still
        # has to carry the existing direct grants over to the new model id.
        requested_roles = updates.allowed_app_roles
        renamed = model.model_id != previous_model_id
        if requested_roles is None and renamed:
            current = await role_service.get_roles_for_model(previous_model_id)
            requested_roles = [a.role_id for a in current if a.grant_type == "direct"]

        if requested_roles is not None:
            await role_service.set_roles_for_model(
                model.model_id,
                requested_roles,
                admin_user,
                previous_model_id=previous_model_id,
            )

        await role_service.hydrate_model_roles([model])
        if needs_ack:
            _record_provider_review_enabled(
                admin_user,
                model,
                before={"enabled": existing.enabled, "dataHandling": existing.effective_data_handling.value},
            )

        return model

    except ValueError as e:
        # Duplicate modelId, or an unknown AppRole was named
        logger.warning("Model update failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error updating enabled model", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error updating enabled model: {str(e)}"
        )


@router.delete("/managed-models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_managed_model_endpoint(
    model_id: str,
    admin_user: User = Depends(require_models_admin),
):
    """
    Delete an enabled model (admin only).

    This endpoint permanently removes a model from the system.

    Args:
        model_id: Model identifier
        admin_user: Authenticated admin user (injected by dependency)

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 404 if model not found
            - 500 if server error
    """
    logger.info("Admin deleting enabled model")

    try:
        # Read the provider model id before deleting — roles key their grants on
        # it, and we need to strip those so no role keeps granting a dead model.
        existing = await get_managed_model(model_id)

        # A retired model redirects to this one: deleting it would leave that
        # redirect pointing at a model with no row, which runs unmetered
        # (docs/specs/model-retirement.md §2).
        if existing:
            dependants = [
                m.model_name
                for m in await list_all_managed_models()
                if m.replaced_by == existing.model_id and m.id != existing.id
            ]
            if dependants:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{existing.model_name} is the replacement for "
                        f"{', '.join(sorted(dependants))}. Choose a different replacement first."
                    ),
                )

        deleted = await delete_managed_model(model_id)

        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model with ID '{model_id}' not found"
            )

        if existing:
            await get_model_role_service().revoke_model_from_all_roles(
                existing.model_id, admin_user
            )

        return None

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error deleting enabled model", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error deleting enabled model: {str(e)}"
        )


# ---------------------------------------------------------------- model icons
# Writing an icon is editing the catalog, so it rides the admin.models scope.
# Reading is deliberately NOT here: every signed-in user renders these in the
# chat model picker, so the serve route lives on the user-facing /models router.
@router.post("/managed-models/{model_id}/icon", response_model=ManagedModelIconResponse)
async def upload_managed_model_icon(
    model_id: str,
    file: UploadFile = File(...),
    admin_user: User = Depends(require_models_admin),
):
    """Upload a custom icon for a model (admin only).

    Square PNG or JPEG, at least 256×256 and at most 400 KB; stored re-encoded at
    512×512, which is also what strips EXIF. Prefer setting ``iconSlug`` when we
    ship a logo for the vendor — it stays a crisp, theme-aware vector. Rejections
    carry the limit and the supplied value, since "invalid image" sends an admin
    back to the file picker with nothing to change.
    """
    content = await file.read()
    try:
        icon_key, icon_url = await upload_model_icon(model_id, content)
    except ModelIconError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    except Exception as e:
        logger.error("Unexpected error uploading model icon", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to upload model icon: {str(e)}")

    return ManagedModelIconResponse(model_id=model_id, icon_key=icon_key, icon_url=icon_url)


@router.delete("/managed-models/{model_id}/icon", response_model=ManagedModelIconResponse)
async def delete_managed_model_icon(
    model_id: str,
    admin_user: User = Depends(require_models_admin),
):
    """Remove the uploaded icon, falling back to the model's ``iconSlug`` (admin only).

    Separate from clearing ``iconSlug`` through the model form on purpose: the two
    are independent, and an admin who uploaded the wrong file should get their
    built-in logo back rather than a blank tile.
    """
    try:
        icon_key, icon_url = await remove_model_icon(model_id)
    except ModelIconError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    except Exception as e:
        logger.error("Unexpected error removing model icon", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to remove model icon: {str(e)}")

    return ManagedModelIconResponse(model_id=model_id, icon_key=icon_key, icon_url=icon_url)


@router.get("/managed-models/{model_id}/roles", response_model=List[ModelRoleAssignment])
async def get_managed_model_roles(
    model_id: str,
    admin_user: User = Depends(require_models_admin),
):
    """
    List every AppRole that grants access to a model, and how.

    Each assignment is tagged `direct` (the role lists the model in its
    grantedModels), `wildcard` (the role grants '*'), or `inherited` (a parent
    role grants it). Only `direct` grants are editable from the model form —
    the others are changed by editing the role.

    Replaces the old POST /sync-roles endpoint: role records are now the single
    source of truth, so there is nothing left to reconcile.

    Args:
        model_id: Model identifier (the record's internal id)
        admin_user: Authenticated admin user (injected by dependency)

    Returns:
        List[ModelRoleAssignment]

    Raises:
        HTTPException:
            - 401 if not authenticated
            - 403 if user lacks admin role
            - 404 if model not found
            - 500 if server error
    """
    logger.info("Admin listing roles for model")

    try:
        model = await get_managed_model(model_id)
        if not model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model with ID '{model_id}' not found"
            )

        return await get_model_role_service().get_roles_for_model(model.model_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error listing model roles", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error listing model roles: {str(e)}"
        )


# ========== Include Quota Management Subrouter ==========
from .quota.routes import router as quota_router

router.include_router(quota_router)

# ========== Include Quota Requests Subrouter ==========
# Its own delegable scope (admin.quota_requests), so the request queue can be
# delegated without the tier editor. Mounted always; every handler 404s while
# QUOTA_REQUESTS_ENABLED is off (checked after the scope dependency).
from .quota_requests.routes import router as quota_requests_router

router.include_router(quota_requests_router)

# ========== Include AWS Limits Subrouter ==========
# Service Quotas monitoring and increase requests (GitHub issue #12), scope
# admin.aws_limits. Mounted always; every handler 404s while
# AWS_LIMITS_ENABLED is off (checked after the scope dependency).
from .aws_limits.routes import router as aws_limits_router

router.include_router(aws_limits_router)

# ========== Include Personal Assistants Subrouter ==========
# Blueprints for personal assistants (docs/specs/personal-assistants.md §3.3),
# scope admin.personal_assistants. Mounted always; every handler 404s while
# PERSONAL_ASSISTANTS_ENABLED is off (checked after the scope dependency).
from .personal_assistants.routes import router as personal_assistants_router

router.include_router(personal_assistants_router)

# ========== Include Cost Dashboard Subrouter ==========
from .costs.routes import router as costs_router

router.include_router(costs_router)

# Release ledger (docs/specs/release-ledger.md §6.1): admin.costs, and 404s
# while RELEASE_LEDGER_ENABLED is off (auth first).
from .costs.ledger_routes import router as costs_ledger_router

router.include_router(costs_ledger_router)

# Spend per Agent, read from the same ledger rows and behind the same flag.
from .costs.agent_spend_routes import router as costs_agent_spend_router

router.include_router(costs_agent_spend_router)

# ========== Include Feedback Eval-Sampling Subrouter ==========
from .feedback.routes import router as feedback_admin_router

router.include_router(feedback_admin_router)

# ========== Include User Admin Subrouter ==========
from .users.routes import router as users_router

router.include_router(users_router)

# ========== Include Role Picker Subrouter ==========
# ⚠️ Must be included BEFORE the roles CRUD router below: its `/roles/{role_id}` is a
# single-segment catch-all and would answer `GET /roles/picker-options` as a lookup of a
# role by that id (system_admin-only, so a delegated admin would get a 403 again).
from .roles.picker import router as role_picker_router

router.include_router(role_picker_router)

# ========== Include Roles Admin Subrouter ==========
from .roles.routes import router as roles_router

router.include_router(roles_router)

# ========== Include Role Default-Pins Subrouter (Marketplace D9) ==========
# Its own module, mounted on the same ``/roles`` prefix: the AppRole record is the source
# of truth for a default pin, but a pin is NOT a permission — keeping it out of the role
# CRUD routes is the same separation the storage keeps (see ``assistants/role_pins.py``).
# Every route depends on ``require_marketplace_admin``, so the surface 404s while the
# marketplace kill switch is off.
from .roles.agent_pins import router as role_agent_pins_router

router.include_router(role_agent_pins_router)

# ========== Include Tools Admin Subrouter ==========
from .tools.routes import router as tools_router

router.include_router(tools_router)

# ========== Include Skills Admin Subrouter (conditional) ==========
# Skills feature deferred to a later release; off by default. While off the
# admin catalog API is unmounted so the surface 404s, but the data and code
# remain intact.
if skills_enabled():
    from .skills.routes import router as skills_router

    router.include_router(skills_router)

# ========== Include Skill Scripts Admin Subrouter ==========
# One skill's scripts, wherever they are reviewed, and the admin switch
# (skill-code-sandbox §8.10), scope admin.skill_scripts. Mounted always: the
# switch also governs the Word tools' skill scripts, whichever flags are on.
from .skill_scripts.routes import router as skill_scripts_router

router.include_router(skill_scripts_router)

# ========== Include Agent Marketplace Admin Subrouter ==========
# Mounted unconditionally; every route depends on ``require_marketplace_admin``, which
# 404s while AGENT_MARKETPLACE_ENABLED is off (the ``/agents`` surface pattern) rather
# than being unmounted at import time.
from .agents.routes import router as agent_marketplace_admin_router

router.include_router(agent_marketplace_admin_router)

# ========== Include OAuth Admin Subrouter ==========
from .oauth.routes import router as oauth_admin_router

router.include_router(oauth_admin_router)

# ========== Include File-Source Adapters Admin Subrouter ==========
from .file_sources.routes import router as file_sources_admin_router

router.include_router(file_sources_admin_router)

# ========== Include Export-Target Adapters Admin Subrouter ==========
from .export_targets.routes import router as export_targets_admin_router

router.include_router(export_targets_admin_router)

# ========== Include Auth Providers Admin Subrouter ==========
from .auth_providers.routes import router as auth_providers_router

router.include_router(auth_providers_router)

# ========== Include Audit Log Admin Subrouter ==========
from .audit.routes import router as audit_router

router.include_router(audit_router)

# ========== Include User Menu Links Admin Subrouter ==========
from .user_menu_links.routes import router as user_menu_links_admin_router

router.include_router(user_menu_links_admin_router)

# ========== Include Task Models Admin Subrouter ==========
from .task_models.routes import router as task_models_admin_router

router.include_router(task_models_admin_router)

# ========== Include Model Lifecycle Admin Subrouter ==========
from .model_lifecycle.routes import router as model_lifecycle_admin_router

router.include_router(model_lifecycle_admin_router)

# ========== Include Compaction Settings Admin Subrouter ==========
# Mounted always; every handler 404s while COMPACTION_SETTINGS_ENABLED is off
# (checked after the scope dependency).
from .compaction.routes import router as compaction_admin_router

router.include_router(compaction_admin_router)

# ========== Include System Prompts Admin Subrouter ==========
from .system_prompts.routes import router as system_prompts_admin_router

router.include_router(system_prompts_admin_router)

# ========== Include Agent Templates Admin Subrouter ==========
from .agent_templates.routes import router as agent_templates_admin_router

router.include_router(agent_templates_admin_router)

# ========== Include Announcements Admin Subrouter (conditional) ==========
# Default ON with a kill switch. While ANNOUNCEMENTS_ENABLED=false the admin
# authoring API is unmounted so the surface 404s, but the data and code remain
# intact (the SKILLS_ENABLED mount pattern).
if announcements_enabled():
    from .announcements.routes import router as announcements_admin_router

    router.include_router(announcements_admin_router)

# ========== Include Projects Admin Subrouter (conditional) ==========
# Mounted only while PROJECTS_ENABLED (default on), like announcements above.
if projects_enabled():
    from .projects.routes import router as projects_admin_router

    router.include_router(projects_admin_router)

# ========== Include User Grants Admin Subrouter (conditional) ==========
# Mounted only while USER_GRANTS_ENABLED (default on). The
# routes are full-admin only, never scope-delegated: see the module docstring
# for why a grant surface cannot be delegated.
if user_grants_enabled():
    from .user_grants.routes import router as user_grants_admin_router

    router.include_router(user_grants_admin_router)

# ========== Include Fine-Tuning Admin Subrouter (conditional) ==========
if os.environ.get("FINE_TUNING_ENABLED", "false").lower() == "true":
    from .fine_tuning.routes import router as fine_tuning_admin_router

    router.include_router(fine_tuning_admin_router)
