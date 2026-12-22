"""AgentCore context middleware.

Bridges request headers into BedrockAgentCoreContext so that downstream code
(e.g. IdentityClient token lookups) can access the per-invocation workload
identity token and OAuth2 callback URL without threading them through every
function call.

Header sources differ by API:
    - Inference API: the AgentCore Runtime gateway injects WorkloadAccessToken,
      OAuth2CallbackUrl, X-Amzn-Bedrock-AgentCore-Runtime-Session-Id, and
      X-Amzn-Request-Id automatically on every proxied invocation.
    - App API: the frontend supplies OAuth2CallbackUrl explicitly on the
      settings-page connector calls; WorkloadAccessToken is absent (the
      IdentityClient mints one via the AGENTCORE_RUNTIME_WORKLOAD_NAME
      fallback instead).

The middleware is a no-op when headers are absent (local dev, app-api calls
that don't need OAuth context), which keeps tests and `python -m main` runs
working without mocks. Each header is independently validated and applied,
so a missing or rejected header doesn't suppress the others.
"""

import logging
import os
from urllib.parse import urlparse

from bedrock_agentcore.runtime import BedrockAgentCoreContext
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from apis.shared.middleware.proxied_redirect import forwarded_prefix
from apis.shared.oauth.native_consent import NATIVE_CALLBACK_PATH, native_callback_scheme

logger = logging.getLogger(__name__)

HEADER_WORKLOAD_ACCESS_TOKEN = "WorkloadAccessToken"
HEADER_OAUTH2_CALLBACK_URL = "OAuth2CallbackUrl"
HEADER_SESSION_ID = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
HEADER_REQUEST_ID = "X-Amzn-Request-Id"

# The frontend always posts to `/oauth-complete` (see
# `frontend/ai.client/src/app/settings/connectors/services/user-connectors.service.ts`).
# Pinning the path closes off path-traversal and arbitrary-endpoint variants of
# the same attack class once the origin is allowlisted.
_ALLOWED_CALLBACK_PATH = "/oauth-complete"


def _allowed_callback_origins() -> frozenset[str]:
    """Origins that are allowed to set `OAuth2CallbackUrl`.

    Reuses `CORS_ORIGINS` (set by CDK on both inference-api and app-api
    tasks) as the trust boundary: the frontend lives at one of those origins,
    so its callback URL must too. Read at request time so tests can
    monkeypatch the env var.
    """
    raw = os.environ.get("CORS_ORIGINS", "")
    return frozenset(o.strip().rstrip("/") for o in raw.split(",") if o.strip())


def _is_safe_callback_url(url: str, prefix: str = "") -> bool:
    """Return True iff `url` is a callback app-api lets AgentCore return to.

    The header is client-supplied (see `user-connectors.service.ts`), so an
    authenticated user could otherwise pivot the OAuth redirect to an
    attacker-controlled origin and capture what it carries. Two shapes are
    allowed, both on an allowlisted origin with no query or fragment:

    - the web app's `/oauth-complete`;
    - the native app's forward, `<prefix>/connectors/native-callback/<scheme>`
      for a scheme in `NATIVE_AUTH_REDIRECT_URIS`
      (`apis.shared.oauth.native_consent`). `prefix` is the one the proxy
      stripped from this request, so the app sends its own base URL's path.

    An app's own scheme is never allowed: AgentCore refuses it.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc:
        return False
    if parsed.query or parsed.fragment or parsed.params:
        return False
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in _allowed_callback_origins():
        return False
    if parsed.path == _ALLOWED_CALLBACK_PATH:
        return True
    return native_callback_scheme(parsed.path, prefix) is not None


class AgentCoreContextMiddleware(BaseHTTPMiddleware):
    """Populates BedrockAgentCoreContext from Runtime request headers."""

    async def dispatch(self, request: Request, call_next) -> Response:
        workload_token = request.headers.get(HEADER_WORKLOAD_ACCESS_TOKEN)
        if workload_token:
            BedrockAgentCoreContext.set_workload_access_token(workload_token)

        callback_url = request.headers.get(HEADER_OAUTH2_CALLBACK_URL)
        if callback_url:
            if _is_safe_callback_url(callback_url, forwarded_prefix(request.headers)):
                BedrockAgentCoreContext.set_oauth2_callback_url(callback_url)
            else:
                logger.warning(
                    "Rejected OAuth2CallbackUrl header: not in CORS_ORIGINS "
                    "allowlist with path %s or %s/<native scheme>",
                    _ALLOWED_CALLBACK_PATH,
                    NATIVE_CALLBACK_PATH,
                )

        session_id = request.headers.get(HEADER_SESSION_ID)
        if session_id:
            BedrockAgentCoreContext.set_request_context(
                request_id=request.headers.get(HEADER_REQUEST_ID, ""),
                session_id=session_id,
            )

        return await call_next(request)
