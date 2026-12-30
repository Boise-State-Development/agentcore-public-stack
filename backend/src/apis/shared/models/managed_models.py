"""Storage service for managed models

This service handles CRUD operations for managed models.
Requires DynamoDB storage via DYNAMODB_MANAGED_MODELS_TABLE_NAME.
"""

import asyncio
import logging
import os
import uuid
from typing import List, Optional
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

from apis.shared.caching import config_cache
from .data_handling import DataHandling, requires_provider_review, resolve_data_handling
from .long_context import long_context_window_problem
from .models import ManagedModel, ManagedModelCreate, ManagedModelUpdate, ModelStatus

logger = logging.getLogger(__name__)


# Providers whose models prompt-cache by default when the field is unset.
# Adding a provider? See .kiro/steering/model-caching.md.
_CACHING_DEFAULT_PROVIDERS = ('bedrock', 'bedrock-responses')

# Providers where caching is not optional — see _resolve_supports_caching.
_CACHING_FORCED_PROVIDERS = ('bedrock-responses',)


def _resolve_supports_caching(supports_caching: Optional[bool], provider: str) -> bool:
    """
    Resolve the supports_caching value based on explicit setting or provider defaults.

    Args:
        supports_caching: Explicit value from model data (None if not set)
        provider: The model provider (bedrock, openai, gemini, mantle,
            bedrock-responses)

    Returns:
        bool: Whether the model supports caching
    """
    normalized_provider = provider.lower()

    # On bedrock-responses caching is a fact, not a setting: it is implicit and
    # server-side, and nothing we send turns it off. A stored False there would
    # be untrue, and its only practical effect is that the cache rates get
    # cleared — which prices cached tokens at $0.00 while the provider bills
    # them in full. On a warm conversation nearly every input token is a cache
    # read, so that is close to total under-reporting of the model's spend.
    #
    # Normalized rather than honored, exactly like `apiMode` on the same
    # transport, so no client can persist the impossible state.
    if normalized_provider in _CACHING_FORCED_PROVIDERS:
        return True

    if supports_caching is not None:
        return supports_caching

    # Default behavior: Bedrock Converse models, and the bedrock-runtime
    # Responses transport. Admins can explicitly set this to False for Bedrock
    # models that don't support it.
    #
    # Deliberately NOT 'mantle': Mantle hosts open-weight models that mostly
    # don't cache, and openai.gpt-5.4 there is implicit-only with no write fee.
    return normalized_provider in _CACHING_DEFAULT_PROVIDERS


# The two OpenAI-compatible Bedrock surfaces. Both ride the OpenAI wire
# protocol with a short-term bearer token; they differ in host, IAM and
# model-id shape. The `apiMode` / `region` fields are meaningful on both,
# which is why they are wire-named generically even though the Python
# attributes still carry the historical `mantle_` prefix.
_OPENAI_SURFACE_PROVIDERS = ('mantle', 'bedrock-responses')


def _resolve_mantle_api_mode(api_mode: Optional[str], provider: str) -> Optional[str]:
    """Resolve the OpenAI-compatible API surface for a model.

    On ``provider == 'mantle'`` this selects Chat Completions vs the Responses
    API — a per-model fact Mantle exposes no API to discover. Defaults to
    ``'chat'`` when unset.

    On ``provider == 'bedrock-responses'`` the answer is fixed: that transport
    exists precisely because GPT-5.6 serves prompt caching only over the
    Responses API, so an admin cannot select Chat Completions there. Anything
    stored is normalized to ``'responses'`` rather than honored — a model
    silently downgraded to Chat Completions would lose caching, which is the
    whole point of the transport, and would fail quietly rather than loudly.

    ``None`` for every other provider (the field is inert there).
    """
    normalized_provider = provider.lower()
    if normalized_provider == 'bedrock-responses':
        return 'responses'
    if normalized_provider != 'mantle':
        return None
    mode = (api_mode or '').lower()
    return mode if mode in ('chat', 'responses') else 'chat'


def _resolve_mantle_region(region: Optional[str], provider: str) -> Optional[str]:
    """Resolve the region override for an OpenAI-compatible Bedrock surface.

    Meaningful on both ``'mantle'`` and ``'bedrock-responses'`` — pins
    inference to a specific region independent of the app's region, and drives
    both the endpoint host and the region the bearer token is signed for.
    ``None`` (fall back to the app's region at agent-build time) when unset or
    for other providers.
    """
    if provider.lower() not in _OPENAI_SURFACE_PROVIDERS:
        return None
    return region or None

# Initialize DynamoDB client
dynamodb = boto3.resource('dynamodb')


async def _clear_existing_default_cloud(table_name: str, exclude_id: Optional[str] = None) -> None:
    """
    Clear isDefault flag from all models in DynamoDB except the specified one.

    Args:
        table_name: DynamoDB table name
        exclude_id: Model ID to exclude from clearing (the new default)
    """
    table = dynamodb.Table(table_name)

    try:
        # Scan for all models
        response = table.scan(
            FilterExpression='begins_with(PK, :pk_prefix)',
            ExpressionAttributeValues={
                ':pk_prefix': 'MODEL#'
            }
        )

        items = response.get('Items', [])

        # Handle pagination
        while 'LastEvaluatedKey' in response:
            response = table.scan(
                FilterExpression='begins_with(PK, :pk_prefix)',
                ExpressionAttributeValues={
                    ':pk_prefix': 'MODEL#'
                },
                ExclusiveStartKey=response['LastEvaluatedKey']
            )
            items.extend(response.get('Items', []))

        # Update any models that have isDefault=True
        for item in items:
            model_id = item.get('id')

            # Skip the excluded model
            if exclude_id and model_id == exclude_id:
                continue

            # If this model is currently default, clear it
            if item.get('isDefault', False):
                table.update_item(
                    Key={
                        'PK': f'MODEL#{model_id}',
                        'SK': f'MODEL#{model_id}'
                    },
                    UpdateExpression='SET #isDefault = :false, #updatedAt = :now',
                    ExpressionAttributeNames={
                        '#isDefault': 'isDefault',
                        '#updatedAt': 'updatedAt'
                    },
                    ExpressionAttributeValues={
                        ':false': False,
                        ':now': datetime.now(timezone.utc).isoformat()
                    }
                )
                logger.info(f"Cleared default flag from model: {item.get('modelName', model_id)}")

    except ClientError as e:
        logger.error(f"Failed to clear existing default in DynamoDB: {e}")
        raise


def _python_to_dynamodb(obj):
    """
    Convert Python objects to DynamoDB-compatible format.
    Converts floats to Decimal for DynamoDB storage.
    """
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {k: _python_to_dynamodb(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_python_to_dynamodb(item) for item in obj]
    elif isinstance(obj, datetime):
        return obj.isoformat()
    return obj


def _dynamodb_to_python(obj):
    """
    Convert DynamoDB objects to Python format.
    Converts Decimal to float for JSON serialization.
    """
    if isinstance(obj, Decimal):
        return float(obj)
    elif isinstance(obj, dict):
        return {k: _dynamodb_to_python(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_dynamodb_to_python(item) for item in obj]
    return obj


async def create_managed_model(model_data: ManagedModelCreate) -> ManagedModel:
    """
    Create a new managed model

    Args:
        model_data: Model creation data

    Returns:
        ManagedModel: Created model with ID and timestamps

    Raises:
        ValueError: If a model with the same modelId already exists
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    created = await _create_managed_model_cloud(model_data, managed_models_table)
    # Invalidate here rather than in the admin route: every write to this table
    # funnels through these three functions, so a future caller cannot forget.
    config_cache.invalidate(config_cache.MANAGED_MODELS)
    return created


async def _create_managed_model_cloud(model_data: ManagedModelCreate, table_name: str) -> ManagedModel:
    """
    Create a new managed model in DynamoDB

    Args:
        model_data: Model creation data
        table_name: DynamoDB table name

    Returns:
        ManagedModel: Created model

    Raises:
        ValueError: If a model with the same modelId already exists
    """
    problem = long_context_window_problem(
        model_data.long_context_max_input_tokens,
        model_data.long_context_threshold_tokens,
        model_data.max_input_tokens,
    )
    if problem:
        raise ValueError(problem)

    table = dynamodb.Table(table_name)

    # Check if model with same modelId already exists using GSI
    try:
        response = table.query(
            IndexName='ModelIdIndex',
            KeyConditionExpression='GSI1PK = :gsi1pk',
            ExpressionAttributeValues={
                ':gsi1pk': f'MODEL#{model_data.model_id}'
            },
            Limit=1
        )

        if response.get('Items'):
            raise ValueError(f"Model with modelId '{model_data.model_id}' already exists")

    except ClientError as e:
        if e.response['Error']['Code'] != 'ResourceNotFoundException':
            logger.error(f"Error checking for existing model: {e}")
            raise

    # If setting as default, clear any existing default first
    if model_data.is_default:
        await _clear_existing_default_cloud(table_name)

    # Generate unique ID and timestamps
    model_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    # Create model object
    model = ManagedModel(
        id=model_id,
        model_id=model_data.model_id,
        model_name=model_data.model_name,
        short_description=model_data.short_description,
        icon_slug=model_data.icon_slug,
        provider=model_data.provider,
        provider_name=model_data.provider_name,
        input_modalities=model_data.input_modalities,
        output_modalities=model_data.output_modalities,
        max_input_tokens=model_data.max_input_tokens,
        max_output_tokens=model_data.max_output_tokens,
        # allowed_app_roles is intentionally not set here: it is derived from the
        # AppRole records on read (see app_api/admin/services/model_roles.py).
        # The caller writes the requested roles through to those records.
        available_to_roles=model_data.available_to_roles,
        enabled=model_data.enabled,
        input_price_per_million_tokens=model_data.input_price_per_million_tokens,
        output_price_per_million_tokens=model_data.output_price_per_million_tokens,
        cache_write_price_per_million_tokens=model_data.cache_write_price_per_million_tokens,
        cache_read_price_per_million_tokens=model_data.cache_read_price_per_million_tokens,
        speech_input_price_per_million_tokens=model_data.speech_input_price_per_million_tokens,
        speech_output_price_per_million_tokens=model_data.speech_output_price_per_million_tokens,
        long_context_threshold_tokens=model_data.long_context_threshold_tokens,
        long_context_input_multiplier=model_data.long_context_input_multiplier,
        long_context_output_multiplier=model_data.long_context_output_multiplier,
        long_context_max_input_tokens=model_data.long_context_max_input_tokens or None,
        knowledge_cutoff_date=model_data.knowledge_cutoff_date,
        supports_caching=_resolve_supports_caching(model_data.supports_caching, model_data.provider),
        is_default=model_data.is_default,
        is_featured=model_data.is_featured,
        mantle_api_mode=_resolve_mantle_api_mode(model_data.mantle_api_mode, model_data.provider),
        mantle_region=_resolve_mantle_region(model_data.mantle_region, model_data.provider),
        supported_params=model_data.supported_params,
        status=model_data.status,
        replaced_by=model_data.replaced_by,
        retires_on=model_data.retires_on,
        retirement_note=model_data.retirement_note,
        data_handling=resolve_data_handling(model_data.model_id, model_data.data_handling),
        data_handling_notice=model_data.data_handling_notice,
        created_at=now,
        updated_at=now,
    )

    # Prepare DynamoDB item
    item = {
        'PK': f'MODEL#{model_id}',
        'SK': f'MODEL#{model_id}',
        'GSI1PK': f'MODEL#{model_data.model_id}',
        'GSI1SK': f'MODEL#{model_id}',
        'id': model_id,
        'modelId': model_data.model_id,
        'modelName': model_data.model_name,
        'provider': model_data.provider,
        'providerName': model_data.provider_name,
        'inputModalities': model_data.input_modalities,
        'outputModalities': model_data.output_modalities,
        'maxInputTokens': model_data.max_input_tokens,
        'availableToRoles': model_data.available_to_roles,
        'enabled': model_data.enabled,
        'inputPricePerMillionTokens': model_data.input_price_per_million_tokens,
        'outputPricePerMillionTokens': model_data.output_price_per_million_tokens,
        'supportsCaching': _resolve_supports_caching(model_data.supports_caching, model_data.provider),
        'isDefault': model_data.is_default,
        'isFeatured': model_data.is_featured,
        'status': model_data.status.value,
        'dataHandling': resolve_data_handling(model_data.model_id, model_data.data_handling).value,
        'createdAt': now.isoformat(),
        'updatedAt': now.isoformat(),
    }

    # Add optional fields
    if model_data.max_output_tokens is not None:
        item['maxOutputTokens'] = model_data.max_output_tokens
    if model_data.cache_write_price_per_million_tokens is not None:
        item['cacheWritePricePerMillionTokens'] = model_data.cache_write_price_per_million_tokens
    if model_data.cache_read_price_per_million_tokens is not None:
        item['cacheReadPricePerMillionTokens'] = model_data.cache_read_price_per_million_tokens
    if model_data.speech_input_price_per_million_tokens is not None:
        item['speechInputPricePerMillionTokens'] = model_data.speech_input_price_per_million_tokens
    if model_data.speech_output_price_per_million_tokens is not None:
        item['speechOutputPricePerMillionTokens'] = model_data.speech_output_price_per_million_tokens
    if model_data.long_context_threshold_tokens is not None:
        item['longContextThresholdTokens'] = model_data.long_context_threshold_tokens
    if model_data.long_context_input_multiplier is not None:
        item['longContextInputMultiplier'] = model_data.long_context_input_multiplier
    if model_data.long_context_output_multiplier is not None:
        item['longContextOutputMultiplier'] = model_data.long_context_output_multiplier
    if model_data.long_context_max_input_tokens:
        item['longContextMaxInputTokens'] = model_data.long_context_max_input_tokens
    if model_data.knowledge_cutoff_date is not None:
        item['knowledgeCutoffDate'] = model_data.knowledge_cutoff_date
    if model_data.short_description:
        item['shortDescription'] = model_data.short_description
    if model_data.icon_slug:
        item['iconSlug'] = model_data.icon_slug
    resolved_api_mode = _resolve_mantle_api_mode(model_data.mantle_api_mode, model_data.provider)
    if resolved_api_mode is not None:
        item['apiMode'] = resolved_api_mode
    resolved_region = _resolve_mantle_region(model_data.mantle_region, model_data.provider)
    if resolved_region is not None:
        item['region'] = resolved_region
    if model_data.supported_params is not None:
        item['supportedParams'] = model_data.supported_params.model_dump(by_alias=True, exclude_none=True)
    if model_data.replaced_by:
        item['replacedBy'] = model_data.replaced_by
    if model_data.retires_on:
        item['retiresOn'] = model_data.retires_on
    if model_data.retirement_note:
        item['retirementNote'] = model_data.retirement_note
    if model_data.data_handling_notice:
        item['dataHandlingNotice'] = model_data.data_handling_notice

    # Convert floats to Decimal for DynamoDB
    item = _python_to_dynamodb(item)

    try:
        # Put item with condition to prevent overwrites
        table.put_item(
            Item=item,
            ConditionExpression='attribute_not_exists(PK)'
        )

        logger.info(f"💾 Created managed model in DynamoDB: {model.model_name} (ID: {model_id})")
        return model

    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            raise ValueError(f"Model with ID '{model_id}' already exists")
        logger.error(f"Failed to create managed model in DynamoDB: {e}")
        raise


async def get_managed_model(model_id: str) -> Optional[ManagedModel]:
    """
    Get an managed model by ID

    Args:
        model_id: Model identifier

    Returns:
        ManagedModel if found, None otherwise
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    return await _get_managed_model_cloud(model_id, managed_models_table)


async def _get_managed_model_cloud(model_id: str, table_name: str) -> Optional[ManagedModel]:
    """
    Get an managed model from DynamoDB

    Args:
        model_id: Model identifier
        table_name: DynamoDB table name

    Returns:
        ManagedModel if found, None otherwise
    """
    table = dynamodb.Table(table_name)

    try:
        response = table.get_item(
            Key={
                'PK': f'MODEL#{model_id}',
                'SK': f'MODEL#{model_id}'
            }
        )

        item = response.get('Item')
        if not item:
            return None

        # Convert DynamoDB Decimal to Python float
        item = _dynamodb_to_python(item)

        # Remove DynamoDB-specific keys
        item.pop('PK', None)
        item.pop('SK', None)
        item.pop('GSI1PK', None)
        item.pop('GSI1SK', None)

        return ManagedModel.model_validate(item)

    except ClientError as e:
        logger.error(f"Failed to get managed model from DynamoDB: {e}")
        return None


async def list_managed_models(user_roles: Optional[List[str]] = None) -> List[ManagedModel]:
    """
    List managed models, optionally filtered by user roles (legacy JWT role check).

    NOTE: This function uses legacy JWT role filtering. For new code, prefer using
    ModelAccessService.filter_accessible_models() which supports both AppRoles
    and legacy JWT roles.

    Args:
        user_roles: List of user JWT roles for filtering (None = admin view, all models)

    Returns:
        List of ManagedModel objects
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    models = await _list_managed_models_cloud(managed_models_table)

    # Filter by user roles if provided (legacy JWT role check only)
    # For hybrid AppRole + JWT role filtering, use ModelAccessService
    if user_roles is not None:
        models = [
            model for model in models
            if model.enabled and any(role in model.available_to_roles for role in user_roles)
        ]

    return models


async def list_all_managed_models() -> List[ManagedModel]:
    """
    List all managed models without any filtering.

    This is the base function for admin views and for use with
    ModelAccessService which handles access filtering separately.

    Returns:
        List of all ManagedModel objects
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    return await _list_managed_models_cloud(managed_models_table)


async def find_managed_model_by_model_id(model_id: str) -> Optional[ManagedModel]:
    """The catalog row whose provider ``modelId`` is ``model_id``, or ``None``.

    Reads the same cached scan as :func:`list_all_managed_models` but parses only
    the matching item, so a single-model lookup does not pay to validate the
    whole catalog. Raises like ``list_all_managed_models`` when the catalog
    cannot be read; callers that must fail open catch it.
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    items = await config_cache.get_or_load(
        config_cache.MANAGED_MODELS,
        lambda: asyncio.to_thread(_scan_managed_model_items, managed_models_table),
    )
    for item in items:
        if item.get('modelId') != model_id:
            continue
        # A fresh dict: the cached items are shared by every caller.
        item = _dynamodb_to_python(item)
        for key in ('PK', 'SK', 'GSI1PK', 'GSI1SK'):
            item.pop(key, None)
        return ManagedModel.model_validate(item)
    return None


async def get_default_managed_model() -> Optional[ManagedModel]:
    """The catalog's admin-designated default model (``isDefault``), or ``None``.

    The server-side answer to "which model runs when nothing names one" — a
    scheduled run, an Agent with no ``modelConfig``, a request with
    ``model_id: null``. It must be a catalog row, because that is where pricing
    lives: a fallback id with no row prices every turn at ``None``, which is
    unmetered and free against quota (docs/specs/model-retirement.md §6).

    Only an enabled, non-retired row counts (``validate_lifecycle`` already
    refuses a retired default at write time; this is the backstop, since a
    retired id would be denied at the next hop). Several flagged rows can only come from a race
    in ``_clear_default_flags``; the first in catalog order wins, and that order
    is deterministic (``_sort_models``), so every process picks the same model
    and the agent-cache key stays stable.

    Best-effort: a catalog read failure returns ``None`` so the caller falls
    back rather than blocking the turn. Reads through the 60s config cache.
    """
    try:
        models = await list_all_managed_models()
    except Exception as e:  # noqa: BLE001 - a fallback lookup must never fail the turn
        logger.warning(f"Could not read the model catalog for its default model: {e}")
        return None
    return next(
        (m for m in models if m.is_default and m.enabled and m.status != ModelStatus.RETIRED),
        None,
    )


def _scan_managed_model_items(table_name: str) -> List[dict]:
    """Scan the raw MODEL# items. Blocking; call via ``asyncio.to_thread``."""
    table = dynamodb.Table(table_name)

    response = table.scan(
        FilterExpression='begins_with(PK, :pk_prefix)',
        ExpressionAttributeValues={
            ':pk_prefix': 'MODEL#'
        }
    )

    items = response.get('Items', [])

    # Handle pagination
    while 'LastEvaluatedKey' in response:
        response = table.scan(
            FilterExpression='begins_with(PK, :pk_prefix)',
            ExpressionAttributeValues={
                ':pk_prefix': 'MODEL#'
            },
            ExclusiveStartKey=response['LastEvaluatedKey']
        )
        items.extend(response.get('Items', []))

    return items


def _sort_models(models: List[ManagedModel]) -> None:
    """Order models in place: admin-ordered first, then unordered newest first.

    Every reader of the catalog — the admin list and the user-facing picker —
    goes through the list path, so sorting here is what makes the admin's drag
    order the order users see. Two stable passes rather than one compound key
    because the tiebreak runs the opposite direction (newest first) to the
    primary key (lowest first).

    An unordered model is one created before the catalog was ever ordered, or
    since the last reorder. Sorting it last keeps a fresh addition from
    displacing the curated top of the picker until an admin places it.
    """
    models.sort(key=lambda m: m.created_at, reverse=True)
    models.sort(key=lambda m: (m.sort_order is None, m.sort_order or 0))


async def _list_managed_models_cloud(table_name: str) -> List[ManagedModel]:
    """
    List all managed models from DynamoDB

    The scan is cached per process (see ``apis.shared.caching.config_cache``);
    parsing is not. Callers mutate the models they receive — the admin list
    route hands them straight to ``hydrate_model_roles``, which writes
    ``allowed_app_roles`` in place — so each caller must get objects it owns.

    Args:
        table_name: DynamoDB table name

    Returns:
        List of ManagedModel objects
    """
    models = []

    try:
        items = await config_cache.get_or_load(
            config_cache.MANAGED_MODELS,
            lambda: asyncio.to_thread(_scan_managed_model_items, table_name),
        )

        # Convert items to ManagedModel objects
        for item in items:
            try:
                # Convert DynamoDB Decimal to Python float
                item = _dynamodb_to_python(item)

                # Remove DynamoDB-specific keys
                item.pop('PK', None)
                item.pop('SK', None)
                item.pop('GSI1PK', None)
                item.pop('GSI1SK', None)

                model = ManagedModel.model_validate(item)
                models.append(model)

            except Exception as e:
                # JUSTIFICATION: When listing models from DynamoDB, individual model parsing
                # failures should not break the entire list operation. We skip corrupted models
                # and continue processing others. This provides better UX than failing completely.
                logger.warning(f"Failed to parse model from DynamoDB: {e}")
                continue

        _sort_models(models)

        logger.info(f"Found {len(models)} managed models in DynamoDB")
        return models

    except ClientError as e:
        logger.error(f"Failed to list managed models from DynamoDB: {e}", exc_info=True)
        # Propagate error - listing failures should be visible to the user
        from fastapi import HTTPException
        from apis.shared.errors import ErrorCode, create_error_response
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Failed to list managed models from database",
                detail=str(e)
            )
        )


async def update_managed_model(model_id: str, updates: ManagedModelUpdate) -> Optional[ManagedModel]:
    """
    Update an managed model

    Args:
        model_id: Model identifier
        updates: Fields to update

    Returns:
        Updated ManagedModel if found, None otherwise
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    updated = await _update_managed_model_cloud(model_id, updates, managed_models_table)
    config_cache.invalidate(config_cache.MANAGED_MODELS)
    return updated


async def _update_managed_model_cloud(model_id: str, updates: ManagedModelUpdate, table_name: str) -> Optional[ManagedModel]:
    """
    Update an managed model in DynamoDB

    Args:
        model_id: Model identifier
        updates: Fields to update
        table_name: DynamoDB table name

    Returns:
        Updated ManagedModel if found, None otherwise

    Raises:
        ValueError: If updating modelId to a value that already exists for another model
    """
    table = dynamodb.Table(table_name)

    # Get the existing model first
    existing_model = await _get_managed_model_cloud(model_id, table_name)
    if not existing_model:
        return None

    # Get update data
    update_data = updates.model_dump(exclude_none=True, by_alias=True)

    # An instruction to the route, not a field of the row.
    update_data.pop('acknowledgeDataHandling', None)
    # The covered-model floor: a row naming a covered model is provider_review
    # whatever the update asked for (apis/shared/models/data_handling.py).
    final_model_id = update_data.get('modelId') or existing_model.model_id
    # Only written when it changes something, so a no-op save stays a no-op.
    stored_short_of_floor = (
        requires_provider_review(final_model_id)
        and existing_model.data_handling != DataHandling.PROVIDER_REVIEW
    )
    if 'dataHandling' in update_data or stored_short_of_floor:
        update_data['dataHandling'] = resolve_data_handling(
            final_model_id,
            DataHandling(update_data['dataHandling']) if 'dataHandling' in update_data else existing_model.data_handling,
        ).value

    # Role access is owned by the AppRole records, not the model item. The admin
    # route writes allowedAppRoles through to each role's grantedModels and the
    # value is derived back on read, so persisting it here would only create a
    # copy that drifts out of date.
    update_data.pop('allowedAppRoles', None)

    if not update_data:
        return existing_model  # No updates to apply

    # Judged on the row as it will be: an update carries only some of the three fields.
    problem = long_context_window_problem(
        update_data.get('longContextMaxInputTokens', existing_model.long_context_max_input_tokens),
        update_data.get('longContextThresholdTokens', existing_model.long_context_threshold_tokens),
        update_data.get('maxInputTokens', existing_model.max_input_tokens),
    )
    if problem:
        raise ValueError(problem)

    # Check if modelId is being updated and if it conflicts with another model
    if 'modelId' in update_data:
        new_model_id = update_data['modelId']
        if new_model_id != existing_model.model_id:
            # Check for duplicates using GSI
            try:
                response = table.query(
                    IndexName='ModelIdIndex',
                    KeyConditionExpression='GSI1PK = :gsi1pk',
                    ExpressionAttributeValues={
                        ':gsi1pk': f'MODEL#{new_model_id}'
                    },
                    Limit=1
                )

                # Check if the found item is a different model
                items = response.get('Items', [])
                for item in items:
                    if item.get('id') != model_id:
                        raise ValueError(f"Model with modelId '{new_model_id}' already exists")

            except ClientError as e:
                if e.response['Error']['Code'] != 'ResourceNotFoundException':
                    logger.error(f"Error checking for existing model: {e}")
                    raise

    # If setting as default, clear any existing default first (exclude this model)
    if update_data.get('isDefault', False):
        await _clear_existing_default_cloud(table_name, exclude_id=model_id)

    # Build update expression
    update_expression_parts = []
    remove_expression_parts = []
    expression_attribute_names = {}
    expression_attribute_values = {}

    # '' on iconSlug is the wire value for "clear it" — None can't be, because
    # the model_dump above drops None fields, which is what makes a PATCH a
    # PATCH. Removing the attribute rather than storing '' keeps the record
    # shaped like one that never had an icon.
    # The lifecycle strings share that contract (docs/specs/model-retirement.md §7).
    for clearable in ('iconSlug', 'replacedBy', 'retiresOn', 'retirementNote', 'dataHandlingNotice'):
        if update_data.get(clearable) == '':
            update_data.pop(clearable)
            remove_expression_parts.append(f'#{clearable}')
            expression_attribute_names[f'#{clearable}'] = clearable

    # 0 is the same "clear it" for the long-context window.
    if update_data.get('longContextMaxInputTokens') == 0:
        update_data.pop('longContextMaxInputTokens')
        remove_expression_parts.append('#longContextMaxInputTokens')
        expression_attribute_names['#longContextMaxInputTokens'] = 'longContextMaxInputTokens'

    # A str-Enum member must reach DynamoDB as its plain value.
    if 'status' in update_data:
        update_data['status'] = ModelStatus(update_data['status']).value

    # Add updatedAt timestamp
    update_data['updatedAt'] = datetime.now(timezone.utc).isoformat()

    # Track if we need to update GSI keys
    update_gsi = 'modelId' in update_data and update_data['modelId'] != existing_model.model_id

    for key, value in update_data.items():
        attr_name = f"#{key}"
        attr_value = f":{key}"
        update_expression_parts.append(f"{attr_name} = {attr_value}")
        expression_attribute_names[attr_name] = key
        expression_attribute_values[attr_value] = _python_to_dynamodb(value)

    # Update GSI keys if modelId changed
    if update_gsi:
        new_model_id = update_data['modelId']
        expression_attribute_names['#GSI1PK'] = 'GSI1PK'
        expression_attribute_values[':GSI1PK'] = f'MODEL#{new_model_id}'
        update_expression_parts.append('#GSI1PK = :GSI1PK')

    update_expression = "SET " + ", ".join(update_expression_parts)
    if remove_expression_parts:
        update_expression += " REMOVE " + ", ".join(remove_expression_parts)

    try:
        response = table.update_item(
            Key={
                'PK': f'MODEL#{model_id}',
                'SK': f'MODEL#{model_id}'
            },
            UpdateExpression=update_expression,
            ExpressionAttributeNames=expression_attribute_names,
            ExpressionAttributeValues=expression_attribute_values,
            ReturnValues='ALL_NEW',
            ConditionExpression='attribute_exists(PK)'
        )

        # Convert response to ManagedModel
        item = response.get('Attributes')
        if not item:
            return None

        # Convert DynamoDB Decimal to Python float
        item = _dynamodb_to_python(item)

        # Remove DynamoDB-specific keys
        item.pop('PK', None)
        item.pop('SK', None)
        item.pop('GSI1PK', None)
        item.pop('GSI1SK', None)

        updated_model = ManagedModel.model_validate(item)
        logger.info(f"💾 Updated managed model in DynamoDB: {updated_model.model_name} (ID: {model_id})")
        return updated_model

    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            return None  # Model not found
        logger.error(f"Failed to update managed model in DynamoDB: {e}")
        raise


async def reorder_managed_models(ordered_ids: List[str]) -> List[ManagedModel]:
    """Persist the catalog order: each model's ``sortOrder`` becomes its index.

    A dedicated writer rather than a field on ``ManagedModelUpdate`` for the same
    reason as ``write_model_icon_key``: an order is a property of the whole
    catalog, not of one record. A per-model field would let the model form save
    a stale position over a drag that happened after the form was opened.

    Args:
        ordered_ids: Every managed model's record id (the UUID), exactly once.

    Returns:
        The full catalog in its new order.

    Raises:
        ValueError: If ``ordered_ids`` has duplicates, or isn't exactly the set of
            models in the table — the caller reordered a stale catalog.
    """
    table_name = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not table_name:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")

    if len(set(ordered_ids)) != len(ordered_ids):
        raise ValueError("Model order lists a model more than once")

    # Read the table, not the cache: validating against a copy up to a minute
    # old could accept an order that omits a model created in that window.
    items = await asyncio.to_thread(_scan_managed_model_items, table_name)
    current = {item.get('id'): item.get('sortOrder') for item in items}
    if set(ordered_ids) != set(current):
        raise ValueError(
            "Model order doesn't match the current catalog — it was changed "
            "elsewhere. Reload and try again."
        )

    table = dynamodb.Table(table_name)
    try:
        for index, model_id in enumerate(ordered_ids):
            # A drag moves a few rows; skip the ones already in place.
            if current[model_id] is not None and int(current[model_id]) == index:
                continue
            # The condition matters: update_item on a missing key creates it,
            # and a model deleted mid-reorder would come back as a bare
            # {PK, SK, sortOrder} item that fails to parse on every list.
            table.update_item(
                Key={'PK': f'MODEL#{model_id}', 'SK': f'MODEL#{model_id}'},
                UpdateExpression='SET #sortOrder = :sortOrder',
                ExpressionAttributeNames={'#sortOrder': 'sortOrder'},
                ExpressionAttributeValues={':sortOrder': index},
                ConditionExpression='attribute_exists(PK)',
            )
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            raise ValueError(
                "A model was deleted while the catalog was being reordered. "
                "Reload and try again."
            ) from e
        logger.error(f"Failed to reorder managed models: {e}")
        raise
    finally:
        # Also on failure: a reorder that dies partway has still moved rows.
        config_cache.invalidate(config_cache.MANAGED_MODELS)

    logger.info(f"↕️ Reordered {len(ordered_ids)} managed models")
    return await _list_managed_models_cloud(table_name)


async def write_model_icon_key(model_id: str, icon_key: Optional[str]) -> None:
    """Set or clear a model's uploaded-icon key, and nothing else.

    A dedicated writer rather than a field on ``ManagedModelUpdate`` because the
    key is not admin-supplied data: it is produced by the upload path from the
    bytes it just stored. Routing it through the general update model would make
    it forgeable from the model form — an admin could point one model's record at
    another's object, or at any key in the bucket.

    Invalidates the catalog cache, or the new icon would not appear for up to a
    minute on the task that served the upload.
    """
    table_name = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not table_name:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")

    table = dynamodb.Table(table_name)
    key = {'PK': f'MODEL#{model_id}', 'SK': f'MODEL#{model_id}'}
    now = datetime.now(timezone.utc).isoformat()

    try:
        if icon_key:
            table.update_item(
                Key=key,
                UpdateExpression='SET #iconKey = :iconKey, #updatedAt = :updatedAt',
                ExpressionAttributeNames={'#iconKey': 'iconKey', '#updatedAt': 'updatedAt'},
                ExpressionAttributeValues={':iconKey': icon_key, ':updatedAt': now},
                ConditionExpression='attribute_exists(PK)',
            )
        else:
            table.update_item(
                Key=key,
                UpdateExpression='SET #updatedAt = :updatedAt REMOVE #iconKey',
                ExpressionAttributeNames={'#iconKey': 'iconKey', '#updatedAt': 'updatedAt'},
                ExpressionAttributeValues={':updatedAt': now},
                ConditionExpression='attribute_exists(PK)',
            )
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            raise ValueError(f"Model not found: {model_id}") from e
        logger.error(f"Failed to write icon key for model {model_id}: {e}")
        raise

    config_cache.invalidate(config_cache.MANAGED_MODELS)
    logger.info(f"🖼️ model-icons: record {model_id} now points at {icon_key or '(none)'}")


async def delete_managed_model(model_id: str) -> bool:
    """
    Delete an managed model

    Args:
        model_id: Model identifier

    Returns:
        True if deleted, False if not found
    """
    managed_models_table = os.environ.get('DYNAMODB_MANAGED_MODELS_TABLE_NAME')
    if not managed_models_table:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    deleted = await _delete_managed_model_cloud(model_id, managed_models_table)
    config_cache.invalidate(config_cache.MANAGED_MODELS)
    return deleted


async def _delete_managed_model_cloud(model_id: str, table_name: str) -> bool:
    """
    Delete an managed model from DynamoDB

    Args:
        model_id: Model identifier
        table_name: DynamoDB table name

    Returns:
        True if deleted, False if not found
    """
    table = dynamodb.Table(table_name)

    try:
        response = table.delete_item(
            Key={
                'PK': f'MODEL#{model_id}',
                'SK': f'MODEL#{model_id}'
            },
            ReturnValues='ALL_OLD',
            ConditionExpression='attribute_exists(PK)'
        )

        # Check if item was actually deleted
        attributes = response.get('Attributes')
        if attributes:
            # The record is gone; its uploaded icon should go with it. Best-effort
            # and after the fact — an orphaned object costs pennies, while failing
            # the delete over one would leave the admin with a model they can't
            # remove. A built-in iconSlug has no object to clean up.
            icon_key = attributes.get('iconKey')
            if icon_key:
                from apis.shared.models.model_icons import get_model_icon_store
                get_model_icon_store().delete(icon_key)
            logger.info(f"🗑️  Deleted managed model from DynamoDB: {model_id}")
            return True
        return False

    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            return False  # Model not found - this is expected
        logger.error(f"Failed to delete managed model from DynamoDB: {e}", exc_info=True)
        # Propagate error - delete failures should be visible to the user
        from fastapi import HTTPException
        from apis.shared.errors import ErrorCode, create_error_response
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Failed to delete managed model from database",
                detail=str(e)
            )
        )
