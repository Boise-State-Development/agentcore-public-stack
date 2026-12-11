"""What every ``/v1`` route shares: the availability check, the credential,
the rate limit. docs/specs/api-key-coding-tool-gateway.md §5.2, §5.8, §5.9.
"""

import logging
import os
from typing import Optional

from fastapi import HTTPException, status

from apis.app_api.chat.api_key_guard import RateLimitPolicy
from apis.shared import quota as shared_quota
from apis.shared.feature_flags import api_key_gateway_enabled

from .errors import refusal

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_PER_MINUTE = 120


def gateway_available() -> None:
    """The ``/v1`` router's one dependency: every route 404s unless the gateway may run.

    Off while ``API_KEY_GATEWAY_ENABLED`` is off, and also while quota
    enforcement is off: quota is the only thing between a key and unbounded
    spend, so a deployment that disabled it does not get the gateway.
    """
    if not api_key_gateway_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    if not shared_quota.is_quota_enforcement_enabled():
        logger.error(
            "API_KEY_GATEWAY_ENABLED is on but quota enforcement is off; "
            "the /v1 gateway stays unavailable until quota is enforced"
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def rate_limit_per_minute() -> int:
    """``API_KEY_GATEWAY_RATE_LIMIT_PER_MINUTE``, an app-api env var; default 120 (D2).

    A coding agent makes one request per tool round trip plus background
    calls, so api-converse's 60 is too low. A value that is not a positive
    whole number falls back to the default. shortcut: no CDK plumbing; add the
    usual config.ts / platform.yml wiring when a deployment needs to change it.
    """
    raw = os.environ.get("API_KEY_GATEWAY_RATE_LIMIT_PER_MINUTE", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    return value if value > 0 else DEFAULT_RATE_LIMIT_PER_MINUTE


def v1_rate_limit() -> RateLimitPolicy:
    """The ``/v1`` allowance, on its own counter (``RATE#v1#<key>``)."""
    return RateLimitPolicy(max_requests=rate_limit_per_minute(), bucket="v1")


def api_key_from_headers(x_api_key: Optional[str], authorization: Optional[str]) -> str:
    """The platform API key from ``x-api-key`` or ``Authorization: Bearer``.

    A ``Bearer`` value is only ever a platform key handed to
    ``ApiKeyService.validate_key``; it is never decoded as a JWT. Any other
    ``Authorization`` scheme (the terminal client's ``BFF``) is not a key and
    is ignored here, as is a session cookie: a ``/v1`` call never runs as a
    browser or terminal session. Both headers with different values is refused.
    """
    bearer: Optional[str] = None
    if authorization:
        scheme, _, value = authorization.strip().partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            bearer = value.strip()
    header_key = x_api_key.strip() if x_api_key and x_api_key.strip() else None

    if header_key and bearer and header_key != bearer:
        raise refusal(401, "invalid_key", "x-api-key and Authorization carry different keys; send one")
    key = header_key or bearer
    if not key:
        raise refusal(401, "invalid_key", "Missing API key: send it in x-api-key or Authorization: Bearer")
    return key
