"""``POST /v1/messages/count_tokens``: Anthropic's token count for API-key holders.

docs/specs/api-key-coding-tool-gateway.md §5.5. Claude Code calls it for
``/context``, fanning out one count per system-prompt section, CLAUDE.md file,
agent and deferred tool. A failed count is not free: Claude Code 2.1.x then
makes a billed one-token ``/v1/messages`` call to read the count from usage
(plan review r3 #1). So this route answers a number whenever it can.

1. Key and owner (``lookup_api_key_owner``, cached for
   ``AUTH_CACHE_SECONDS``: see ``_key_owner``), the ``v1-count`` rate limit
   on every call, the owner's quota tier (D1: a user with no tier is refused
   on every API-key route), then model access (``check_model_access``:
   retirement and RBAC). Only the tier is checked, not spend, and no cost row
   is written: counting is free on Bedrock.
2. Map the model as ``/v1/messages`` does, then strip the inference-profile
   prefix: ``CountTokens`` takes only the base id
   (``anthropic.claude-sonnet-4-6``) and refuses the profile id (spike F7).
   A Claude model ``CountTokens`` does not support is counted with
   ``PROXY_COUNT_MODEL_ID`` instead.
3. Call the SigV4 ``bedrock-runtime`` ``CountTokens`` operation with an
   InvokeModel body built from the request. Never forward to the
   ``/anthropic`` route's ``count_tokens``: it answers 200 with an
   ``UnknownOperationException`` body (F7).
4. Answer ``{"input_tokens": N}``. Only a non-Claude model is a 404.

The boto3 call runs on this route's own small pool, never api-converse's
Bedrock pool, so a ``/context`` burst cannot refuse other users' api-converse
calls (r3 #2). A key may have ``PER_KEY_CONCURRENCY`` counts in flight; more
wait their turn, up to ``WAIT_SECONDS``, rather than being refused.

No prompt content is logged.
"""

import asyncio
import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, Optional, Set, Tuple

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from apis.app_api.chat.api_key_guard import (
    ApiKeyCallRefused,
    RateLimitPolicy,
    check_model_access,
    check_rate_limit,
    lookup_api_key_owner,
)
from apis.app_api.chat.bedrock_offload import RETRY_AFTER_SECONDS
from apis.shared import quota as shared_quota
from apis.shared.auth.api_keys.models import ValidatedApiKey
from apis.shared.auth.models import User

from .common import api_key_from_headers
from .errors import anthropic_error, refusal, render_refusal_anthropic
from .messages import anthropic_aliases, resolve_catalog_model_id
from .upstream_anthropic import region

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])

BEDROCK_ANTHROPIC_VERSION = "bedrock-2023-05-31"

#: The Claude base id that counts for a Claude model ``CountTokens`` does not
#: support. Supported in us-west-2 on 2026-11-30, as is Haiku 4.5; Opus 4.7,
#: Opus 5.5, Sonnet 5, Sonnet 5.5 and Haiku 5.5 are not.
#: shortcut: proxy tokenizer; newer models may tokenize up to ~1.35x more, so
#: the count can run low. Count with the real id once Bedrock supports it
#: (the real id is always tried first).
PROXY_COUNT_MODEL_ID = "anthropic.claude-sonnet-4-6"

#: A separate allowance from ``/v1/messages`` (``RATE#v1-count#<key>``): one
#: ``/context`` sends dozens of counts at once, and counting is free.
COUNT_RATE_LIMIT = RateLimitPolicy(max_requests=600, bucket="v1-count")

#: Threads for CountTokens calls in this process. A count takes ~100-300 ms.
POOL_SIZE = 8
#: Counts one key may have in flight; the rest wait.
PER_KEY_CONCURRENCY = 4
#: How long a count waits for its turn before a 429.
WAIT_SECONDS = 10.0

#: The request fields that are model input. shortcut: everything else
#: (``context_management``, ``metadata``, ``anthropic-beta``...) is dropped,
#: because InvokeModel refuses fields it does not know and an unknown beta;
#: a count is an estimate. Forward more if a dropped field turns out to
#: change the count by a lot.
_INPUT_FIELDS = ("messages", "system", "tools", "tool_choice", "thinking")

#: What a custom tool keeps. Claude Code adds ``strict``, ``defer_loading``,
#: ``eager_input_streaming`` and ``input_examples``, which need beta headers
#: InvokeModel refuses ("Extra inputs are not permitted"; ``strict`` also
#: demands ``additionalProperties``). ``cache_control`` is accepted (live,
#: 2026-11-30) and costs no tokens.
_CUSTOM_TOOL_FIELDS = ("type", "name", "description", "input_schema", "cache_control")
#: Dropped from a typed (Anthropic-defined) tool, which otherwise keeps its own
#: documented fields (``max_characters``, ``display_width_px``...).
_BETA_TOOL_FIELDS = frozenset({"strict", "defer_loading", "eager_input_streaming", "input_examples", "allowed_callers"})

_OUR_FAULT_MESSAGE = "The gateway could not reach the model service. Please try again later."
_NO_TIER_MESSAGE = "No quota tier configured. Please contact your administrator."


def base_model_id(model_id: str) -> str:
    """``us.anthropic.claude-sonnet-4-6`` → ``anthropic.claude-sonnet-4-6``."""
    prefix, dot, rest = model_id.partition(".")
    return rest if dot and rest.startswith("anthropic.") else model_id


def _count_tool(tool: Any) -> Any:
    if not isinstance(tool, dict):
        return tool
    if tool.get("type") in (None, "custom"):
        return {k: tool[k] for k in _CUSTOM_TOOL_FIELDS if k in tool}
    return {k: v for k, v in tool.items() if k not in _BETA_TOOL_FIELDS}


def _count_message(message: Any) -> Any:
    """A mid-conversation ``role: "system"`` message, as user text.

    InvokeModel refuses the role ("Unexpected role \\"system\\""); the count
    only needs its tokens. Consecutive user messages are accepted.
    """
    if not isinstance(message, dict) or message.get("role") != "system":
        return message
    content = message.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    return {"role": "user", "content": content}


def invoke_model_body(body: Dict[str, Any]) -> bytes:
    """The InvokeModel body ``CountTokens`` counts, from an Anthropic request.

    InvokeModel requires ``anthropic_version`` and ``max_tokens``. The count
    does not depend on ``max_tokens``, but it must exceed a thinking budget.
    """
    out: Dict[str, Any] = {k: body[k] for k in _INPUT_FIELDS if k in body}
    if isinstance(out.get("tools"), list):
        out["tools"] = [_count_tool(tool) for tool in out["tools"]]
    if isinstance(out.get("messages"), list):
        out["messages"] = [_count_message(message) for message in out["messages"]]
    out["anthropic_version"] = BEDROCK_ANTHROPIC_VERSION
    budget = 0
    thinking = body.get("thinking")
    if isinstance(thinking, dict) and isinstance(thinking.get("budget_tokens"), int):
        budget = thinking["budget_tokens"]
    out["max_tokens"] = budget + 1
    return json.dumps(out, ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# The pool, the client and the waiting gates
# ---------------------------------------------------------------------------

_lock = threading.Lock()
#: The executor's own lock. ``_get_executor`` runs on the event loop; sharing
#: ``_lock`` would make the loop wait while a worker builds the boto3 client.
_executor_lock = threading.Lock()
_client: Any = None
_executor: Optional[ThreadPoolExecutor] = None
#: Base ids ``CountTokens`` said it does not support; counted with the proxy
#: from then on, without asking again. Process-lifetime; a few entries.
_unsupported: Set[str] = set()


def _bedrock_client() -> Any:
    """One client per process: boto3 clients are thread-safe, but building
    them concurrently from the default session is not (r3 #5)."""
    global _client
    with _lock:
        if _client is None:
            import boto3
            from botocore.config import Config

            _client = boto3.client(
                "bedrock-runtime",
                region_name=region(),
                config=Config(
                    connect_timeout=5,
                    read_timeout=WAIT_SECONDS,
                    max_pool_connections=POOL_SIZE,
                    retries={"max_attempts": 2, "mode": "standard"},
                ),
            )
        return _client


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="v1-count-tokens")
        return _executor


def reset_for_tests() -> None:
    global _client, _executor
    with _executor_lock:
        if _executor is not None:
            _executor.shutdown(wait=False)
        _executor = None
    with _lock:
        _client = None
    _unsupported.clear()
    _owners.clear()
    _owner_lookups.clear()


# ---------------------------------------------------------------------------
# The key and its owner, reused across one /context burst (review r4 #6)
# ---------------------------------------------------------------------------

#: How long a validated key and its owner are reused by counts. One
#: ``/context`` sends dozens of counts within a second or two; without this,
#: each ran three blocking DynamoDB calls (key lookup, ``lastUsedAt`` write,
#: user read) on the default thread pool every other route shares, which
#: slowed other calls by 1.1-1.6 s in dev (live check r6 step 4).
#: shortcut: a revoked or expired key, or a removed user, can still count for
#: up to this long. Counts are free and run no model; every other route
#: checks the key on each call. Lower it if that ever matters.
AUTH_CACHE_SECONDS = 5.0
#: Entries kept; a full map drops its expired entries, then everything.
_OWNER_CACHE_MAX = 1024

#: sha256(raw key) -> (expires at, monotonic; key; owner). Never the raw key.
_owners: Dict[str, Tuple[float, ValidatedApiKey, User]] = {}
#: sha256(raw key) -> the lookup in flight, shared by a burst's first counts.
#: An entry lives only while its lookup runs, so it never outlives its loop.
_owner_lookups: Dict[str, "asyncio.Future[Tuple[ValidatedApiKey, User]]"] = {}


async def _lookup_and_keep(digest: str, raw_key: str) -> Tuple[ValidatedApiKey, User]:
    key, user = await lookup_api_key_owner(raw_key)
    if len(_owners) >= _OWNER_CACHE_MAX:
        now = time.monotonic()
        for stale in [d for d, entry in _owners.items() if entry[0] <= now]:
            del _owners[stale]
        if len(_owners) >= _OWNER_CACHE_MAX:
            _owners.clear()
    _owners[digest] = (time.monotonic() + AUTH_CACHE_SECONDS, key, user)
    return key, user


async def _key_owner(raw_key: str) -> Tuple[ValidatedApiKey, User]:
    """The key and its owner, from the cache or one shared lookup.

    Counts that arrive together while nothing is cached wait on the same
    lookup instead of each running their own. A refusal (bad key, no
    profile) is never cached. A hit skips the ``lastUsedAt`` write too.
    """
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    entry = _owners.get(digest)
    if entry is not None and entry[0] > time.monotonic():
        return entry[1], entry[2]
    lookup = _owner_lookups.get(digest)
    if lookup is None:
        lookup = asyncio.ensure_future(_lookup_and_keep(digest, raw_key))
        _owner_lookups[digest] = lookup

        def _forget(done: "asyncio.Future[Tuple[ValidatedApiKey, User]]") -> None:
            _owner_lookups.pop(digest, None)
            if not done.cancelled():
                done.exception()  # retrieved, so a refusal nobody awaited is not logged as lost

        lookup.add_done_callback(_forget)
    # Shielded: one client leaving must not cancel the lookup the others wait on.
    return await asyncio.shield(lookup)


class _Gate:
    """Named ``asyncio.Semaphore``s of one size, each dropped once nobody holds
    or waits on it: the map stays as small as the keys counting right now, and
    no semaphore outlives the event loop it was used on."""

    def __init__(self, limit: int):
        self.limit = limit
        self._entries: Dict[str, Tuple[asyncio.Semaphore, int]] = {}

    @asynccontextmanager
    async def hold(self, name: str, deadline: float) -> AsyncIterator[None]:
        """Wait for a slot until ``deadline`` (loop time), else ``TimeoutError``."""
        semaphore, users = self._entries.get(name) or (asyncio.Semaphore(self.limit), 0)
        self._entries[name] = (semaphore, users + 1)
        try:
            remaining = max(0.0, deadline - asyncio.get_running_loop().time())
            await asyncio.wait_for(semaphore.acquire(), remaining)
            try:
                yield
            finally:
                semaphore.release()
        finally:
            semaphore, users = self._entries[name]
            if users <= 1:
                del self._entries[name]
            else:
                self._entries[name] = (semaphore, users - 1)


_per_key = _Gate(PER_KEY_CONCURRENCY)
# The whole pool as one gate, so a count waiting on another key's burst is
# bounded by the same deadline instead of queueing in the executor unbounded.
_pool = _Gate(POOL_SIZE)


async def _run_counted(key_id: str, fn: Callable[[], Any]) -> Any:
    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    async with _per_key.hold(key_id, deadline), _pool.hold("*", deadline):
        return await asyncio.get_running_loop().run_in_executor(_get_executor(), fn)


def _is_unsupported(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    return error.get("Code") == "ValidationException" and "support counting tokens" in (error.get("Message") or "")


def _count(model_id: str, body: Dict[str, Any]) -> Tuple[int, str]:
    """``(input_tokens, the id that counted)``; the proxy for an unsupported id."""
    payload = invoke_model_body(body)  # built here, off the loop: requests reach 5 MB
    client = _bedrock_client()
    if model_id not in _unsupported:
        try:
            response = client.count_tokens(modelId=model_id, input={"invokeModel": {"body": payload}})
            return int(response["inputTokens"]), model_id
        except ClientError as exc:
            if model_id == PROXY_COUNT_MODEL_ID or not _is_unsupported(exc):
                raise
            _unsupported.add(model_id)
    response = client.count_tokens(modelId=PROXY_COUNT_MODEL_ID, input={"invokeModel": {"body": payload}})
    return int(response["inputTokens"]), PROXY_COUNT_MODEL_ID


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


async def _require_quota_tier(user: User) -> None:
    """D1: a user with no quota tier is refused, as on every API-key route.

    The tier alone, from the resolver's cache: a count spends nothing, so
    spend is not read. Only an *error* resolving fails open, as in the guard.
    """
    if not shared_quota.is_quota_enforcement_enabled():
        return
    try:
        resolved = await shared_quota.get_quota_checker().resolver.resolve_user_quota(user)
    except Exception as exc:
        logger.error(f"Error resolving quota tier for user {user.user_id}: {exc}", exc_info=True)
        return
    if not resolved:
        logger.warning(f"No quota tier for user {user.user_id}; refusing count_tokens")
        raise refusal(403, "no_quota_tier", _NO_TIER_MESSAGE)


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

    if _is_unsupported(exc):
        # Only reachable if the proxy itself stops being supported.
        return _not_found(f"Token counting is not available for model {model_id}.")
    if status_code == 400 and "arn:aws:" not in message:
        return anthropic_error(400, "invalid_request", message or "Bedrock refused the request")
    if status_code in (429, 503):
        return render_refusal_anthropic(
            refusal(status_code, "rate_limited", "The model service is busy. Please retry shortly.", retry_after=RETRY_AFTER_SECONDS)
        )
    logger.error(
        "v1/count_tokens: Bedrock refused (status=%s, code=%s): %s",
        status_code,
        code,
        message[:2000],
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
        key, user = await _key_owner(raw_key)
        await check_rate_limit(key, COUNT_RATE_LIMIT)
        await _require_quota_tier(user)
        catalog_id = await resolve_catalog_model_id(model.strip())
        model_id, record = await check_model_access(user, catalog_id)
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    provider = ((record.provider if record else None) or "bedrock").lower()
    if provider != "bedrock" or not anthropic_aliases(model_id):
        return _not_found(f"Token counting is not available for model {model_id}.")

    upstream_id = base_model_id(model_id)
    try:
        input_tokens, counted_with = await _run_counted(key.key_id, lambda: _count(upstream_id, body))
    except TimeoutError:
        logger.warning("v1/count_tokens: no slot within %ss (key=%s)", WAIT_SECONDS, key.key_id)
        return render_refusal_anthropic(
            refusal(429, "too_many_open_calls", "Too many token counts in flight. Please retry shortly.", retry_after=RETRY_AFTER_SECONDS)
        )
    except ClientError as exc:
        return _render_client_error(exc, model_id)
    except (BotoCoreError, KeyError, TypeError, ValueError):
        logger.error("v1/count_tokens: call failed (model=%s)", upstream_id, exc_info=True)
        return anthropic_error(502, "upstream_error", _OUR_FAULT_MESSAGE)

    logger.info(
        "v1/count_tokens (key=%s, model=%s, counted_with=%s, tokens=%s)",
        key.key_id,
        upstream_id,
        counted_with,
        input_tokens,
    )
    return JSONResponse({"input_tokens": input_tokens})
