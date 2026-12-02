"""``GET /v1/models``: the models this API key's owner may use.

docs/specs/api-key-coding-tool-gateway.md §5.6. One list serves Anthropic and
OpenAI clients alike; each entry carries both formats' fields, and both read
``data[].id``. Claude Code's discovery calls ``GET /v1/models?limit=1000``
with a 3 s timeout and follows no redirect, so the path is declared without a
trailing slash and the whole catalog is returned on one page.

Only models a ``/v1`` route serves are listed: Bedrock Claude (both routes),
the open-weight and GPT rows ``/v1/chat/completions`` passes through
(``upstream_openai.serves_chat_completions``), and the GPT and Kimi K3 rows
``/v1/responses`` passes through (``serves_responses``). It is one list for
every format, so a client can be shown a model its own route refuses; each
route's ``model_not_served`` message names the route that serves it.
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse

from apis.app_api.chat.api_key_guard import ApiKeyCallRefused, authenticate_api_key
from apis.shared.models.modalities import is_speech_model
from apis.shared.models.models import ManagedModel, ModelStatus

from .common import api_key_from_headers, v1_rate_limit
from .errors import anthropic_error, render_refusal_anthropic
from .messages import anthropic_aliases
from .upstream_openai import serves_chat_completions, serves_responses

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])


def _model_entry(model: ManagedModel) -> Dict[str, Any]:
    created: Optional[datetime] = getattr(model, "created_at", None)
    return {
        "id": model.model_id,
        "object": "model",
        "type": "model",
        "display_name": model.model_name,
        "created": int(created.timestamp()) if created else 0,
        "created_at": created.isoformat() if created else None,
        "owned_by": model.provider,
    }


def _served(model: ManagedModel) -> bool:
    """A model a ``/v1`` route serves: Claude on the Bedrock provider, or an
    open-weight / GPT row on an OpenAI-surface provider."""
    provider = (model.provider or "bedrock").lower()
    if provider == "bedrock":
        return bool(anthropic_aliases(model.model_id))
    return serves_chat_completions(model.model_id, provider) or serves_responses(model.model_id, provider)


def _listable(model: ManagedModel) -> bool:
    """A chat model a call could run: enabled, not retired, not speech-only, served here."""
    return model.enabled and model.status != ModelStatus.RETIRED and not is_speech_model(model) and _served(model)


@router.get("/models", summary="Models this API key's owner may use")
async def list_models(
    x_api_key: Optional[str] = Header(None, alias="x-api-key"),
    authorization: Optional[str] = Header(None),
):
    try:
        raw_key = api_key_from_headers(x_api_key, authorization)
        _key, user = await authenticate_api_key(raw_key, rate_limit=v1_rate_limit())
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    try:
        from apis.shared.models.managed_models import list_all_managed_models
        from apis.shared.rbac.service import get_app_role_service

        candidates = [m for m in await list_all_managed_models() if _listable(m)]
        # The same predicate a call is checked with (grants_model_access), so
        # the list never offers a model the call would then refuse.
        allowed: List[ManagedModel] = await get_app_role_service().filter_accessible_models(
            user, candidates
        )
    except Exception:
        logger.error("v1/models: listing models failed", exc_info=True)
        return anthropic_error(500, "gateway_error", "Could not list models.")

    allowed.sort(key=lambda m: (m.sort_order if m.sort_order is not None else 1_000_000, m.model_name))
    data = [_model_entry(m) for m in allowed]
    return JSONResponse(
        {
            "object": "list",
            "data": data,
            "has_more": False,
            "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None,
        }
    )
