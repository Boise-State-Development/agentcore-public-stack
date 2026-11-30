"""``POST /v1/messages/count_tokens``: Anthropic's token count for API-key holders.

docs/specs/api-key-coding-tool-gateway.md §5.5. Claude Code calls it for
``/context``; without it, Claude Code estimates from character counts, so
every failure here only costs accuracy.

1. Key, ``/v1`` rate limit and owner (``authenticate_api_key``), then the
   owner's model access (``check_model_access``: retirement and RBAC). No
   quota check and no cost row: counting is free on Bedrock.
2. Map the model as ``/v1/messages`` does, then strip the inference-profile
   prefix: ``CountTokens`` takes only the base id
   (``anthropic.claude-sonnet-4-6``) and refuses the profile id (spike F7).
3. Call the SigV4 ``bedrock-runtime`` ``CountTokens`` operation with an
   InvokeModel body built from the request. Never forward to the
   ``/anthropic`` route's ``count_tokens``: it answers 200 with an
   ``UnknownOperationException`` body (F7).
4. Answer ``{"input_tokens": N}``. A model ``CountTokens`` does not support is
   a 404, so Claude Code falls back to its own estimate (plan review r1 #13).

No prompt content is logged.
"""

import json
import logging
from typing import Any, Dict, Optional

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from apis.app_api.chat.api_key_guard import ApiKeyCallRefused, authenticate_api_key, check_model_access
from apis.app_api.chat.bedrock_offload import (
    RETRY_AFTER_SECONDS,
    CapacityExceeded,
    get_in_flight_cap,
    run_in_thread,
)

from .common import api_key_from_headers, v1_rate_limit
from .errors import anthropic_error, refusal, render_refusal_anthropic
from .messages import anthropic_aliases, resolve_catalog_model_id
from .upstream_anthropic import region

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])

BEDROCK_ANTHROPIC_VERSION = "bedrock-2023-05-31"

#: The request fields that are model input. shortcut: everything else
#: (``context_management``, ``metadata``, ``anthropic-beta``...) is dropped,
#: because InvokeModel refuses fields it does not know and an unknown beta;
#: a count is an estimate. Forward more if a dropped field turns out to
#: change the count by a lot.
_INPUT_FIELDS = ("messages", "system", "tools", "tool_choice", "thinking")

_OUR_FAULT_MESSAGE = "The gateway could not reach the model service. Please try again later."


def base_model_id(model_id: str) -> str:
    """``us.anthropic.claude-sonnet-4-6`` → ``anthropic.claude-sonnet-4-6``."""
    prefix, dot, rest = model_id.partition(".")
    return rest if dot and rest.startswith("anthropic.") else model_id


def invoke_model_body(body: Dict[str, Any]) -> bytes:
    """The InvokeModel body ``CountTokens`` counts, from an Anthropic request.

    InvokeModel requires ``anthropic_version`` and ``max_tokens``. The count
    does not depend on ``max_tokens``, but it must exceed a thinking budget.
    """
    out: Dict[str, Any] = {k: body[k] for k in _INPUT_FIELDS if k in body}
    out["anthropic_version"] = BEDROCK_ANTHROPIC_VERSION
    budget = 0
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and isinstance(thinking.get("budget_tokens"), int):
        budget = thinking["budget_tokens"]
    out["max_tokens"] = budget + 1
    return json.dumps(out, ensure_ascii=False).encode("utf-8")


def _bedrock_client():
    import boto3

    return boto3.client("bedrock-runtime", region_name=region())


def _count(model_id: str, payload: bytes) -> int:
    response = _bedrock_client().count_tokens(
        modelId=model_id, input={"invokeModel": {"body": payload}}
    )
    return int(response["inputTokens"])


def _not_found(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"type": "error", "error": {"type": "not_found_error", "message": message}},
    )


def _render_client_error(exc: ClientError, model_id: str) -> JSONResponse:
    """A Bedrock refusal, in the client's terms.

    The message is relayed only for a 400 that carries no ARN. A 401/403 is
    our IAM, not the user's key, so it is a 502 with fixed text.
    """
    error = exc.response.get("Error", {})
    code = error.get("Code", "")
    message = error.get("Message", "") or ""
    status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 502

    if code == "ValidationException" and "support counting tokens" in message:
        return _not_found(f"Token counting is not available for model {model_id}.")
    if status_code == 400 and "arn:aws:" not in message:
        return anthropic_error(400, "invalid_request", message or "Bedrock refused the request")
    if status_code in (429, 503):
        return render_refusal_anthropic(
            refusal(status_code, "rate_limited", "The model service is busy. Please retry shortly.",
                    retry_after=RETRY_AFTER_SECONDS)
        )
    logger.error(
        "v1/count_tokens: Bedrock refused (status=%s, code=%s): %s",
        status_code, code, message[:2000],
    )
    return anthropic_error(502, "upstream_error", _OUR_FAULT_MESSAGE)


@router.post(
    "/messages/count_tokens",
    summary="Count a Messages request's input tokens (Claude via Bedrock)",
)
async def count_tokens(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="x-api-key"),
    authorization: Optional[str] = Header(None),
):
    try:
        raw_key = api_key_from_headers(x_api_key, authorization)
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    # Body checks first: a malformed request spends no rate-limit token.
    try:
        body = json.loads(await request.body())
    except ValueError:
        return anthropic_error(400, "invalid_request", "Request body must be JSON")
    if not isinstance(body, dict):
        return anthropic_error(400, "invalid_request", "Request body must be a JSON object")
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        return anthropic_error(400, "invalid_request", "model: Field required")

    try:
        key, user = await authenticate_api_key(raw_key, rate_limit=v1_rate_limit())
        catalog_id = await resolve_catalog_model_id(model.strip())
        model_id, record = await check_model_access(user, catalog_id)
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    provider = ((record.provider if record else None) or "bedrock").lower()
    if provider != "bedrock" or not anthropic_aliases(model_id):
        return _not_found(f"Token counting is not available for model {model_id}.")

    # boto3 blocks, so it runs on the Bedrock pool, which the in-flight cap
    # gates so the pool never queues.
    try:
        release_slot = get_in_flight_cap().acquire()
    except CapacityExceeded:
        return render_refusal_anthropic(
            refusal(429, "capacity", "Too many model calls in flight on this server. Please retry shortly.",
                    retry_after=RETRY_AFTER_SECONDS)
        )
    upstream_id = base_model_id(model_id)
    try:
        # The body is built on the pool too: requests reach 5 MB.
        input_tokens = await run_in_thread(lambda: _count(upstream_id, invoke_model_body(body)))
    except ClientError as exc:
        return _render_client_error(exc, model_id)
    except (BotoCoreError, KeyError, TypeError, ValueError):
        logger.error("v1/count_tokens: call failed (model=%s)", upstream_id, exc_info=True)
        return anthropic_error(502, "upstream_error", _OUR_FAULT_MESSAGE)
    finally:
        release_slot()

    logger.info("v1/count_tokens (key=%s, model=%s, tokens=%s)", key.key_id, upstream_id, input_tokens)
    return JSONResponse({"input_tokens": input_tokens})
