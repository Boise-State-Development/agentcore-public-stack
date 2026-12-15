"""The one place that decides whether an API-key model call may run.

Every API-key route calls ``authorize_api_key_call()`` before it touches a
model. It runs, in this order:

1. key validation (401)
2. per-key rate limit (429, fail-open on errors)
3. key owner hydration from the Users table (401 when no profile, 403 when
   an admin suspended the owner)
4. quota (403 with no tier, 429 over the limit; quota *errors* fail open)
5. model retirement (410, or a redirect to the successor)
6. RBAC model access (403)
7. provider routing (Bedrock Converse vs an OpenAI-compatible surface)
8. the in-flight cap for calls that hold a Bedrock worker thread (429)

A refusal is raised as ``ApiKeyCallRefused``. It is an ``HTTPException``, so a
route that wants FastAPI's ``{"detail": "..."}`` body (api-converse) lets it
propagate; a route with its own error format catches it and renders
``kind``/``message``/``retry_after``.

Request-body validation is the route's job and runs *before* the guard. The
route takes ownership of ``ApiKeyCall.release_slot`` as soon as the guard
returns (docs/specs/api-key-coding-tool-gateway.md §5.3).

Because an API key stores no roles of its own, the caller's roles are read
back from the Users table per request (``_build_user_from_api_key``) so this
surface resolves the *same* grants as the cookie-session path. Any new check
added here must take that hydrated ``User`` — never a synthesized one.
"""

import logging
from dataclasses import dataclass
from typing import Callable, Literal, Optional

from fastapi import HTTPException, status

from apis.shared import quota as shared_quota
from apis.shared.auth.api_keys.models import ValidatedApiKey
from apis.shared.auth.models import User
from apis.shared.models.mantle import MantleApiMode
from apis.shared.models.models import ManagedModel
from apis.shared.models.retirement import resolve_effective_model, retired_model_message
from apis.shared.rbac.service import get_app_role_service
from apis.shared.users import UserRepository
from apis.shared.users.models import UserStatus

from .bedrock_offload import RETRY_AFTER_SECONDS, CapacityExceeded, get_in_flight_cap

logger = logging.getLogger(__name__)

# Providers that ride the OpenAI wire protocol rather than Bedrock Converse.
OPENAI_SURFACE_PROVIDERS = ("mantle", "bedrock-responses")

Transport = Literal["converse", "async"]


class ApiKeyCallRefused(HTTPException):
    """The guard refused the call.

    ``status_code``/``detail``/``headers`` render as today's api-converse
    error; ``kind``, ``message`` and ``retry_after`` let other routes render
    the same refusal in their own wire format.
    """

    def __init__(
        self,
        status_code: int,
        kind: str,
        message: str,
        retry_after: Optional[str] = None,
    ) -> None:
        super().__init__(
            status_code=status_code,
            detail=message,
            headers={"Retry-After": retry_after} if retry_after else None,
        )
        self.kind = kind
        self.message = message
        self.retry_after = retry_after


def _no_slot() -> None:
    """Release callable for a call that holds no in-flight slot."""


@dataclass
class ApiKeyCall:
    """Everything a route needs once the guard has let a call through."""

    key: ValidatedApiKey
    user: User  # hydrated from the Users table, never synthesized
    model_id: str  # after a retirement redirect
    record: Optional[ManagedModel]
    provider: str  # normalized: "bedrock" | "mantle" | "bedrock-responses"
    api_mode: MantleApiMode
    region: Optional[str]
    release_slot: Callable[[], None]

    @property
    def is_openai_surface(self) -> bool:
        return self.provider in OPENAI_SURFACE_PROVIDERS


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

async def _validate_api_key(api_key: str) -> ValidatedApiKey:
    """Validate the raw API key and return the ValidatedApiKey, or raise 401."""
    from apis.shared.auth.api_keys.service import get_api_key_service

    service = get_api_key_service()
    validated = await service.validate_key(api_key)
    if validated is None:
        raise ApiKeyCallRefused(
            status.HTTP_401_UNAUTHORIZED, "invalid_key", "Invalid or expired API key"
        )
    return validated


_user_repository: Optional[UserRepository] = None


def get_user_repository() -> Optional[UserRepository]:
    """Module-level UserRepository, or None when no Users table is configured."""
    global _user_repository
    if _user_repository is None:
        repo = UserRepository()
        if repo.enabled:
            _user_repository = repo
    return _user_repository


async def _build_user_from_api_key(validated_key) -> User:
    """Resolve the key owner's real identity for quota and RBAC checks.

    An API key stores only ``key_id``/``user_id``/``name`` — never roles — so
    the caller's roles have to be read back from the Users table, the same
    record the cookie-session path enriches from (``_enrich_user_from_store``
    in ``apis.shared.auth.dependencies``). That record holds the IdP roles
    parsed from the Entra ID token at BFF callback, which is exactly the
    shape ``AppRoleService.resolve_user_permissions`` expects.

    This previously passed a hardcoded ``roles=["user"]`` placeholder. No
    AppRole maps the JWT role ``user``, so permission resolution matched
    nothing and fell back to the ``default`` role — which grants no models —
    and *every* api-converse request 403'd regardless of the owner's actual
    grants.

    Fails closed: a key whose owner has no profile row (deprovisioned, or
    never synced) gets 401 rather than silently degrading to ``default``, and
    a key whose owner an admin suspended gets 403 (GitHub issue #797). The key
    row is kept, so unsuspending the owner brings the same key back.
    """
    repo = get_user_repository()
    profile = await repo.get_user(validated_key.user_id) if repo else None

    if profile is None:
        logger.warning(
            "API key %s references user %s with no profile row; refusing request",
            validated_key.key_id,
            validated_key.user_id,
        )
        raise ApiKeyCallRefused(
            status.HTTP_401_UNAUTHORIZED, "invalid_key", "Invalid or expired API key"
        )

    if profile.status != UserStatus.ACTIVE:
        logger.warning(
            "API key %s belongs to user %s whose status is %s; refusing request",
            validated_key.key_id,
            validated_key.user_id,
            profile.status.value,
        )
        raise ApiKeyCallRefused(
            status.HTTP_403_FORBIDDEN,
            "account_suspended",
            "This API key's owner is suspended. Contact a platform administrator.",
        )

    return User(
        email=profile.email or f"{validated_key.user_id}@api-key",
        user_id=validated_key.user_id,
        name=profile.name or validated_key.name,
        roles=profile.roles or [],
    )


async def _resolve_model_routing(model_id: str) -> tuple[str, Optional[str], Optional[str]]:
    """Resolve (provider, mantle_api_mode, mantle_region) for an external model id.

    Looks the model up in the managed-models catalog by its external id. Falls
    back to the Bedrock Converse path when the model isn't found or the lookup
    fails (fail-safe: unknown ids behave exactly as before this change).
    """
    try:
        from apis.shared.models.managed_models import list_managed_models

        for model in await list_managed_models():
            if model.model_id == model_id:
                return (model.provider or "bedrock", model.mantle_api_mode, model.mantle_region)
    except Exception:
        logger.warning("Model routing lookup failed; defaulting to bedrock", exc_info=True)
    return ("bedrock", None, None)


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RateLimitPolicy:
    """One route family's per-key request allowance per minute.

    ``bucket`` picks the counter (``None`` is api-converse's original
    ``RATE#<key>``; the gateway uses ``"v1"``), so traffic on one surface
    never spends another's allowance.
    """

    max_requests: int = 60
    bucket: Optional[str] = None


API_CONVERSE_RATE_LIMIT = RateLimitPolicy()
RATE_WINDOW_SECONDS = 60


async def _check_rate_limit(validated_key: ValidatedApiKey, policy: RateLimitPolicy) -> None:
    """Spend one request of the key's allowance, or raise 429. Fail-open on errors.

    ``Retry-After`` is the seconds left in the current window (1..60): what
    the caller must actually wait, and never above 60, past which Claude Code
    stops retrying.
    """
    from apis.shared.rate_limit import get_rate_limiter, seconds_left_in_window

    try:
        limiter = get_rate_limiter()
        allowed = await limiter.check_rate_limit(
            validated_key.key_id,
            window_seconds=RATE_WINDOW_SECONDS,
            max_requests=policy.max_requests,
            bucket=policy.bucket,
        )
        if not allowed:
            logger.warning(
                f"Rate limit exceeded for key {validated_key.key_id} "
                f"(user={validated_key.user_id}, bucket={policy.bucket})"
            )
            raise ApiKeyCallRefused(
                429,
                "rate_limited",
                f"Rate limit exceeded. Max {policy.max_requests} requests per minute.",
                retry_after=str(seconds_left_in_window(RATE_WINDOW_SECONDS)),
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Rate limit check error: {exc}", exc_info=True)


async def authenticate_api_key(
    raw_key: str, *, rate_limit: RateLimitPolicy = API_CONVERSE_RATE_LIMIT
) -> tuple[ValidatedApiKey, User]:
    """Steps 1-3 alone: the key, its rate limit, and its hydrated owner.

    For a route that runs no model (``GET /v1/models``) but must still answer
    only to a valid key and only with what the owner's roles allow.
    """
    validated_key = await _validate_api_key(raw_key)
    await _check_rate_limit(validated_key, rate_limit)
    return validated_key, await _build_user_from_api_key(validated_key)


async def lookup_api_key_owner(raw_key: str) -> tuple[ValidatedApiKey, User]:
    """Steps 1 and 3 with no rate limit: the key and its hydrated owner.

    For ``/v1/messages/count_tokens``, which caches this for a few seconds and
    spends its rate limit with ``check_rate_limit`` on every call.
    """
    validated_key = await _validate_api_key(raw_key)
    return validated_key, await _build_user_from_api_key(validated_key)


check_rate_limit = _check_rate_limit


async def authorize_api_key_call(
    raw_key: str,
    model_id: str,
    *,
    transport: Transport,
    rate_limit: RateLimitPolicy = API_CONVERSE_RATE_LIMIT,
) -> ApiKeyCall:
    """Run every API-key check for one model call, or raise ``ApiKeyCallRefused``.

    ``transport`` says how the route will call the model. ``"converse"`` runs
    boto3 on the bounded Bedrock worker pool for Bedrock-provider models, so
    those take an in-flight slot; the OpenAI surfaces ride Strands' async
    client and take none. ``"async"`` never holds a worker thread.

    ``rate_limit`` is the route family's allowance; api-converse keeps 60 a
    minute on its original counter.
    """
    # 1. Key, 2. per-key rate limit (fail-open), 3. the key owner, hydrated
    validated_key, user = await authenticate_api_key(raw_key, rate_limit=rate_limit)
    session_id = f"api-converse-{validated_key.key_id}"

    # 4. Quota. A user with no quota tier is refused, as in web chat. Only an
    # *error* checking quota fails open: an outage must not take the route down.
    if shared_quota.is_quota_enforcement_enabled():
        try:
            quota_checker = shared_quota.get_quota_checker()
            quota_result = await quota_checker.check_quota(user=user, session_id=session_id)
            if not quota_result.allowed:
                # Keyed on the tier, as the agent path is: ``quota_limit`` is
                # also None on an allowed unlimited result.
                if quota_result.tier is None:
                    logger.warning(
                        f"No quota tier for user {validated_key.user_id}; refusing request"
                    )
                    raise ApiKeyCallRefused(
                        status.HTTP_403_FORBIDDEN, "no_quota_tier", quota_result.message
                    )
                logger.warning(
                    f"Quota exceeded for user {validated_key.user_id}: {quota_result.message}"
                )
                raise ApiKeyCallRefused(429, "quota_exceeded", quota_result.message)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(
                f"Error checking quota for user {validated_key.user_id}: {exc}",
                exc_info=True,
            )

    # 5. Model retirement, 6. model access (RBAC)
    model_id, record = await check_model_access(user, model_id)

    # 7. Provider routing — Bedrock Converse vs an OpenAI-compatible Bedrock
    # surface (Mantle, or the Responses API on bedrock-runtime).
    provider, mantle_api_mode, mantle_region = await _resolve_model_routing(model_id)
    normalized_provider = (provider or "").lower()
    try:
        api_mode = (
            MantleApiMode(mantle_api_mode) if mantle_api_mode else MantleApiMode.CHAT_COMPLETIONS
        )
    except ValueError:
        api_mode = MantleApiMode.CHAT_COMPLETIONS
    if normalized_provider == "bedrock-responses":
        # Not admin-selectable: that transport exists because GPT-5.6 caches
        # only over the Responses API. Mirrors the same normalization applied
        # when the model record is written (apis/shared/models/managed_models.py),
        # so a legacy row that predates it can't silently downgrade the model
        # to an uncached Chat Completions call.
        api_mode = MantleApiMode.RESPONSES

    # 8. In-flight cap for calls that run boto3 on the bounded worker pool
    # (``bedrock_offload``). A call the pool cannot take is refused here, as
    # an HTTP 429 the caller's script can act on, rather than queued against
    # the ALB's 60s idle timeout. Taken before any generator is built so a
    # streaming route can refuse with a status code instead of an SSE error.
    release_slot: Callable[[], None] = _no_slot
    if transport == "converse" and normalized_provider not in OPENAI_SURFACE_PROVIDERS:
        try:
            release_slot = get_in_flight_cap().acquire()
        except CapacityExceeded:
            logger.warning(
                "api-converse in-flight cap reached; refusing request "
                f"(user={validated_key.user_id}, key={validated_key.key_id})"
            )
            raise ApiKeyCallRefused(
                429,
                "capacity",
                "Too many model calls in flight on this server. Please retry shortly.",
                retry_after=RETRY_AFTER_SECONDS,
            )

    return ApiKeyCall(
        key=validated_key,
        user=user,
        model_id=model_id,
        record=record,
        provider=normalized_provider,
        api_mode=api_mode,
        region=mantle_region,
        release_slot=release_slot,
    )


async def check_model_access(user: User, model_id: str) -> tuple[str, Optional[ManagedModel]]:
    """Steps 5-6 alone: retirement, RBAC, then the data-handling notice. Returns ``(model_id, record)``.

    ``model_id`` is the successor when a retired model redirects. For a route
    that runs a model call but spends no quota (``/v1/messages/count_tokens``).
    """
    # 5. Model retirement (docs/specs/model-retirement.md §7): a retired model
    # runs as its successor — the caller's response then names the model that
    # actually answered — or, with no successor, is gone.
    effective = await resolve_effective_model(model_id)
    if effective is not None and effective.denied:
        raise ApiKeyCallRefused(
            status.HTTP_410_GONE, "model_retired", retired_model_message(effective.retired)
        )
    if effective is not None and effective.redirected:
        model_id = effective.model_id
    record = effective.record if effective is not None else None

    # 6. Model access (RBAC)
    app_role_service = get_app_role_service()
    access_kwargs = (
        {"record": effective.record, "catalog_read": effective.catalog_read}
        if effective is not None
        else {}
    )
    if not await app_role_service.can_access_model(user, model_id, **access_kwargs):
        if effective is not None and effective.uncataloged:
            # No catalog row means no pricing: the call would be stored at no
            # cost and counted against no quota, so it is refused for everyone.
            raise ApiKeyCallRefused(
                status.HTTP_403_FORBIDDEN,
                "model_not_offered",
                f"Model is not offered on this platform: {model_id}",
            )
        raise ApiKeyCallRefused(
            status.HTTP_403_FORBIDDEN,
            "model_access_denied",
            f"Access denied to model: {model_id}",
        )

    # 6b. Data-handling notice (apis/shared/model_notices/gate.py): a model
    # whose provider keeps conversations for review runs for a key only once
    # its user has confirmed the current notice in the web app. A key has no
    # dialog to show it in, so the refusal names where to go. A standard model
    # returns before any I/O.
    from apis.shared.model_notices import unconfirmed_model_notice

    required = await unconfirmed_model_notice(user.user_id, record)
    if required is not None:
        raise ApiKeyCallRefused(
            status.HTTP_409_CONFLICT,
            "model_notice_required",
            f"{required.model_name} keeps conversations for provider review. Confirm its "
            "data-handling notice in the web app (choose the model in the chat model "
            "picker), then try again.",
        )

    return model_id, record
