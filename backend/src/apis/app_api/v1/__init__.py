"""The coding-tool gateway: OpenAI- and Anthropic-compatible routes for API keys.

docs/specs/api-key-coding-tool-gateway.md. Mounted at the app-api root under
``/v1`` (CloudFront strips ``/api``, so clients use ``https://<host>/api`` or
``https://<host>/api/v1`` as their base URL). Every route 404s while
``API_KEY_GATEWAY_ENABLED`` is off (``common.gateway_available``).

One module per route family (``messages``, ``count_tokens``, ``models``,
``chat_completions``, ``responses``), registered here once,
so a new family is a new file and one ``include_router`` line. Shared parts:
``common`` (credential, rate limit, availability), ``errors`` (every refusal
kind in both wire formats), ``upstream_anthropic`` (the Bedrock call, relay
and usage), ``upstream_openai`` (the pass-through to Bedrock's OpenAI routes
for open-weight and GPT models, Chat Completions and Responses),
``openai_translate`` (OpenAI <-> Anthropic shapes) and ``stream_cap`` (open
calls per key). Cost rows are written by
``apis.app_api.chat.api_key_costs``, shared with api-converse.
"""

from fastapi import APIRouter, Depends

from . import chat_completions, count_tokens, messages, models, responses
from .common import gateway_available

router = APIRouter(prefix="/v1", dependencies=[Depends(gateway_available)])
router.include_router(messages.router)
router.include_router(count_tokens.router)
router.include_router(models.router)
router.include_router(chat_completions.router)
router.include_router(responses.router)

__all__ = ["router"]
