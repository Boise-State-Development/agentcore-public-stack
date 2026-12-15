"""Error bodies in the two wire formats the ``/v1`` routes speak.

Every refusal is an ``ApiKeyCallRefused`` with a status, a ``kind`` and a
message: the shared guard raises the guard kinds, the ``/v1`` routes raise
the rest. Each route renders it in its own client's format with the status
unchanged (docs/specs/api-key-coding-tool-gateway.md §5.3). The table below
names every kind, for both formats, so a new route adds no rows.

``x-should-retry: false`` goes on refusals no retry can fix (quota spent, no
quota tier). Both the Anthropic and the OpenAI SDKs retry a 429 with backoff
unless told not to, which would make a user over quota wait through every
retry on every request.

Upstream (Bedrock) errors the client can act on are not rendered here:
``upstream_anthropic`` forwards those unchanged, because Claude Code's retry
logic matches on Bedrock's own wording.
"""

from dataclasses import dataclass
from typing import Dict, Optional

from fastapi.responses import JSONResponse

from apis.app_api.chat.api_key_guard import ApiKeyCallRefused


@dataclass(frozen=True)
class ErrorKind:
    anthropic_type: str
    openai_type: str
    retry: bool = True


#: Every refusal kind: the guard's (``api_key_guard``) and the gateway's own.
ERROR_KINDS: Dict[str, ErrorKind] = {
    # Guard kinds
    "invalid_key": ErrorKind("authentication_error", "invalid_request_error"),
    # The key is valid but an admin suspended its owner; only an admin can undo it.
    "account_suspended": ErrorKind("permission_error", "invalid_request_error", retry=False),
    "rate_limited": ErrorKind("rate_limit_error", "rate_limit_exceeded"),
    "no_quota_tier": ErrorKind("permission_error", "insufficient_quota", retry=False),
    "quota_exceeded": ErrorKind("rate_limit_error", "insufficient_quota", retry=False),
    "model_retired": ErrorKind("not_found_error", "invalid_request_error"),
    "model_not_offered": ErrorKind("permission_error", "invalid_request_error"),
    "model_access_denied": ErrorKind("permission_error", "invalid_request_error"),
    # Retrying never helps: the user confirms the notice in the web app first.
    "model_notice_required": ErrorKind("permission_error", "invalid_request_error", retry=False),
    "capacity": ErrorKind("overloaded_error", "server_error"),
    # Gateway kinds
    "too_many_open_calls": ErrorKind("rate_limit_error", "rate_limit_exceeded"),
    "invalid_request": ErrorKind("invalid_request_error", "invalid_request_error"),
    "model_not_served": ErrorKind("invalid_request_error", "invalid_request_error"),
    "ambiguous_model": ErrorKind("invalid_request_error", "invalid_request_error"),
    "upstream_error": ErrorKind("api_error", "server_error"),
    "gateway_error": ErrorKind("api_error", "server_error"),
}

_FALLBACK = ErrorKind("api_error", "server_error")


def refusal(status_code: int, kind: str, message: str, retry_after: Optional[str] = None) -> ApiKeyCallRefused:
    """A gateway-side refusal, shaped like the guard's."""
    return ApiKeyCallRefused(status_code, kind, message, retry_after=retry_after)


def _headers(refused: ApiKeyCallRefused, kind: ErrorKind) -> Optional[Dict[str, str]]:
    headers: Dict[str, str] = {}
    if refused.retry_after:
        headers["retry-after"] = refused.retry_after
    if not kind.retry:
        headers["x-should-retry"] = "false"
    return headers or None


def render_refusal_anthropic(refused: ApiKeyCallRefused) -> JSONResponse:
    """``{"type": "error", "error": {"type": ..., "message": ...}}``."""
    kind = ERROR_KINDS.get(refused.kind, _FALLBACK)
    return JSONResponse(
        status_code=refused.status_code,
        content={"type": "error", "error": {"type": kind.anthropic_type, "message": refused.message}},
        headers=_headers(refused, kind),
    )


def render_refusal_openai(refused: ApiKeyCallRefused) -> JSONResponse:
    """``{"error": {"message": ..., "type": ..., "param": null, "code": <kind>}}``."""
    kind = ERROR_KINDS.get(refused.kind, _FALLBACK)
    return JSONResponse(
        status_code=refused.status_code,
        content={
            "error": {
                "message": refused.message,
                "type": kind.openai_type,
                "param": None,
                "code": refused.kind,
            }
        },
        headers=_headers(refused, kind),
    )


def anthropic_error(status_code: int, kind: str, message: str) -> JSONResponse:
    """Shorthand for a gateway-side refusal rendered in Anthropic's format."""
    return render_refusal_anthropic(refusal(status_code, kind, message))
