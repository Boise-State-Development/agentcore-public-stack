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


# The native app's consent callback is `<app scheme>://oauth-complete`
# (docs/specs/native-app-auth.md D9, native connector consent).
_NATIVE_CALLBACK_HOST = "oauth-complete"


def _allowed_native_callback_schemes() -> frozenset[str]:
    """Custom URL schemes a native app may receive a consent callback on.

    Derived from `NATIVE_AUTH_REDIRECT_URIS`, the deployment's allowlist of
    native sign-in redirects, so a deployment that allows its app to sign in
    also allows it to finish a connector's consent, and one that doesn't
    allows neither. Only custom schemes count: an `http(s)` entry (the local
    loopback readout's) never widens the web origin allowlist above. Read at
    request time so tests can monkeypatch the env var.
    """
    raw = os.environ.get("NATIVE_AUTH_REDIRECT_URIS", "")
    schemes = set()
    for entry in raw.split(","):
        try:
            scheme = urlparse(entry.strip()).scheme.lower()
        except ValueError:
            continue
        if scheme and scheme not in ("http", "https"):
            schemes.add(scheme)
    return frozenset(schemes)


def _is_safe_native_callback_url(parsed) -> bool:
    """True iff `parsed` is exactly `<allowlisted app scheme>://oauth-complete`.

    What reaches this URL is AgentCore's redirect after the provider's
    consent: `session_id` (the flow's `request_uri`) and `provider_id`, never
    the authorization code, which the provider sends to AgentCore's own
    callback. `POST /connectors/complete-consent` redeems the `session_id`
    only for the user who started the flow (AgentCore binds it to the
    `userIdentifier`), so an app that captured the scheme would hold nothing
    it could use. `ASWebAuthenticationSession` also hands the callback to the
    app that opened it.
    """
    if parsed.scheme.lower() not in _allowed_native_callback_schemes():
        return False
    if parsed.netloc != _NATIVE_CALLBACK_HOST or parsed.path not in ("", "/"):
        return False
    return not (parsed.query or parsed.fragment or parsed.params)


def _is_safe_callback_url(url: str) -> bool:
    """Return True iff `url` is an allowlisted `/oauth-complete` URL.

    The header is client-supplied (see `user-connectors.service.ts`), so an
    authenticated user can otherwise pivot the OAuth redirect to an
    attacker-controlled origin and capture the authorization code on consent.
    The one other shape allowed is the native app's own scheme
    (`_is_safe_native_callback_url`).
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return _is_safe_native_callback_url(parsed)
    if not parsed.netloc:
        return False
    if parsed.path != _ALLOWED_CALLBACK_PATH:
        return False
    if parsed.query or parsed.fragment:
        return False
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return origin in _allowed_callback_origins()


class AgentCoreContextMiddleware(BaseHTTPMiddleware):
    """Populates BedrockAgentCoreContext from Runtime request headers."""

    async def dispatch(self, request: Request, call_next) -> Response:
        workload_token = request.headers.get(HEADER_WORKLOAD_ACCESS_TOKEN)
        if workload_token:
            BedrockAgentCoreContext.set_workload_access_token(workload_token)

        callback_url = request.headers.get(HEADER_OAUTH2_CALLBACK_URL)
        if callback_url:
            if _is_safe_callback_url(callback_url):
                BedrockAgentCoreContext.set_oauth2_callback_url(callback_url)
            else:
                logger.warning(
                    "Rejected OAuth2CallbackUrl header: not in CORS_ORIGINS "
                    "allowlist with path %s, nor a native app's "
                    "<scheme>://%s",
                    _ALLOWED_CALLBACK_PATH,
                    _NATIVE_CALLBACK_HOST,
                )

        session_id = request.headers.get(HEADER_SESSION_ID)
        if session_id:
            BedrockAgentCoreContext.set_request_context(
                request_id=request.headers.get(HEADER_REQUEST_ID, ""),
                session_id=session_id,
            )

        return await call_next(request)
