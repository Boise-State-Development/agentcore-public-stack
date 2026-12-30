"""Shared error models and utilities for consistent error handling across APIs"""

from enum import Enum
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict


class ErrorCode(str, Enum):
    """Standard error codes for API responses"""

    # Client errors (4xx)
    BAD_REQUEST = "bad_request"
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    VALIDATION_ERROR = "validation_error"
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
    QUOTA_EXCEEDED = "quota_exceeded"

    # Server errors (5xx)
    INTERNAL_ERROR = "internal_error"
    SERVICE_UNAVAILABLE = "service_unavailable"
    TIMEOUT = "timeout"
    # The model provider (Bedrock, OpenAI, Gemini) failed on its side and the
    # automatic retries were spent. Distinct from SERVICE_UNAVAILABLE, which
    # is this platform's own outage: the SPA labels the fault as the
    # provider's on this code and offers "Try again".
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    # The provider has withdrawn the model (Bedrock end of life, or Legacy access
    # that lapsed). Permanent for this model, so never offered as "Try again".
    MODEL_END_OF_LIFE = "model_end_of_life"

    # Agent-specific errors
    AGENT_ERROR = "agent_error"
    TOOL_ERROR = "tool_error"
    MODEL_ERROR = "model_error"
    STREAM_ERROR = "stream_error"
    MAX_TOKENS = "max_tokens"
    # The turn kept calling tools without converging and the tool-loop guard
    # ended it (agents/main_agent/session/hooks/tool_loop_guard.py). The
    # history is intact, so a follow-up continues from where it stopped.
    TOOL_LOOP_LIMIT = "tool_loop_limit"
    # The turn's model keeps conversations for provider review and the user has
    # not confirmed its current notice (apis/shared/model_notices/gate.py).
    # Nothing reached the model; metadata carries the notice for the SPA's dialog.
    MODEL_NOTICE_REQUIRED = "model_notice_required"


class MemoryReadFailed(Exception):
    """A conversation's saved messages could not be read.

    Never raised for a conversation with nothing saved
    (``apis.shared.sessions.memory_reads``).
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"AgentCore Memory read failed: {reason}")
        self.reason = reason


CONVERSATION_UNREADABLE_MESSAGE = (
    "⚠️ I couldn't load the earlier messages in this conversation, so I stopped "
    "instead of answering without them.\n\n"
    "This is usually temporary, and your conversation is still saved. Please send "
    "your message again in a moment."
)


class ErrorDetail(BaseModel):
    """Structured error detail for API responses"""

    model_config = ConfigDict(use_enum_values=True)

    code: ErrorCode
    message: str
    detail: Optional[str] = None
    field: Optional[str] = None  # For validation errors
    metadata: Optional[Dict[str, Any]] = None


class StreamErrorEvent(BaseModel):
    """Error event format for SSE streams.

    This is the legacy error event format. For new implementations,
    use ConversationalErrorEvent which displays errors as assistant messages.
    """

    model_config = ConfigDict(use_enum_values=True)

    error: str  # User-friendly error message
    code: ErrorCode
    detail: Optional[str] = None
    recoverable: bool = False  # Whether client should retry
    metadata: Optional[Dict[str, Any]] = None

    def to_sse_format(self) -> str:
        """Convert to SSE event format"""
        import json
        return f"event: error\ndata: {json.dumps(self.model_dump(exclude_none=True))}\n\n"


class ConversationalErrorEvent(BaseModel):
    """SSE event for streaming errors as conversational assistant messages.

    Instead of returning HTTP errors, this event streams the error as an
    assistant message in the chat, providing better UX. The message is
    also persisted to session history.
    """

    model_config = ConfigDict(use_enum_values=True)

    type: str = "stream_error"
    code: ErrorCode
    message: str  # Markdown-formatted message to display as assistant response
    recoverable: bool = False
    retry_after: Optional[int] = None  # Seconds to wait before retry
    metadata: Optional[Dict[str, Any]] = None

    def to_sse_format(self) -> str:
        """Convert to SSE event format"""
        import json
        return f"event: stream_error\ndata: {json.dumps(self.model_dump(exclude_none=True))}\n\n"


def create_error_response(
    code: ErrorCode,
    message: str,
    detail: Optional[str] = None,
    status_code: int = 500,
    metadata: Optional[Dict[str, Any]] = None
) -> dict:
    """
    Create a standardized error response dictionary.

    Args:
        code: Error code from ErrorCode enum
        message: User-friendly error message
        detail: Optional technical detail for debugging
        status_code: HTTP status code
        metadata: Optional additional error context

    Returns:
        Dictionary suitable for HTTPException detail
    """
    error = ErrorDetail(
        code=code,
        message=message,
        detail=detail,
        metadata=metadata
    )

    return {
        "error": error.model_dump(exclude_none=True),
        "status_code": status_code
    }


def http_status_to_error_code(status_code: int) -> ErrorCode:
    """Map HTTP status codes to ErrorCode enum values"""

    mapping = {
        400: ErrorCode.BAD_REQUEST,
        401: ErrorCode.UNAUTHORIZED,
        403: ErrorCode.FORBIDDEN,
        404: ErrorCode.NOT_FOUND,
        409: ErrorCode.CONFLICT,
        422: ErrorCode.VALIDATION_ERROR,
        429: ErrorCode.RATE_LIMIT_EXCEEDED,
        500: ErrorCode.INTERNAL_ERROR,
        503: ErrorCode.SERVICE_UNAVAILABLE,
        504: ErrorCode.TIMEOUT,
    }

    return mapping.get(status_code, ErrorCode.INTERNAL_ERROR)


# Substrings that identify a transient "the provider is down right now" fault,
# as opposed to a problem with the request. Matched against a LOWERCASED error
# string. Kept as a shared predicate because two independent classifiers need
# the same answer: this module's `build_conversational_error_event`, and the
# force-stop classifier in the agent's stream_processor. They previously
# disagreed by omission — neither recognized a 503 — and a user got "I ran into
# a problem with the AI model" for an outage that had nothing to do with them.
#
# Deliberately narrow. "unavailable" alone would swallow unrelated copy such as
# "the model or feature you're trying to use isn't available", so every entry
# names a modeled Bedrock fault or an unambiguous service-level phrase.
_SERVICE_UNAVAILABLE_MARKERS = (
    "serviceunavailable",
    "service unavailable",
    "service is unavailable",
    "internalserverexception",
    "modelnotready",
    "modeltimeout",
    "503",
    # The OpenAI Responses API's own wording (GPT-6 on bedrock-runtime). Seen
    # in prod surfacing raw as "Agent force-stopped: ..." because neither
    # matched the Bedrock-shaped entries above. "service is temporarily
    # unavailable" does not contain "service is unavailable".
    "temporarily unavailable",
    "server had an error while processing your request",
)


def is_service_unavailable_error(error_lower: str) -> bool:
    """Whether a lowercased error string names a transient provider outage.

    Args:
        error_lower: The error text, ALREADY lowercased by the caller.
    """
    return any(marker in error_lower for marker in _SERVICE_UNAVAILABLE_MARKERS)


# A model its provider has withdrawn. The first wording was captured from Converse
# on dev (2026-12-30, Claude 3 Haiku and Sonnet 4): `ResourceNotFoundException`,
# "This model version has reached the end of its life. Please refer to the AWS
# documentation for more details." The second is Bedrock's refusal of a Legacy
# model an account left idle; it opens with "Access denied", so callers must ask
# this before their access-denied branch. The exception name alone is not enough:
# a mistyped id raises it too.
_MODEL_END_OF_LIFE_MARKERS = (
    "reached the end of its life",
    "marked by provider as legacy",
)


def is_model_end_of_life_error(error_lower: str) -> bool:
    """Whether a lowercased error string says the provider has withdrawn the model."""
    return any(marker in error_lower for marker in _MODEL_END_OF_LIFE_MARKERS)


def model_end_of_life_message(model_name: Optional[str] = None) -> str:
    """The reply when the turn's model no longer exists at its provider.

    One copy for the force-stop classifier and the raised-error path; the stream
    coordinator rebuilds it with the model's name. It never says "try again":
    the same model fails the same way for good. Keeps the leading "⚠️", which
    the coordinator passes through unwrapped.
    """
    subject = model_name.strip() if model_name and model_name.strip() else "This model"
    return (
        f"⚠️ **{subject} is no longer available**\n\n"
        "The provider has retired this model, so sending your message again won't "
        "help. Choose another model to continue this conversation.\n\n"
        "If an agent chose this model, ask the agent's owner to pick a different one."
    )


# Who runs a model, by `ModelProvider` value: (service the user can name, the
# company whose side the fault is on). Bedrock Mantle and the Responses API
# are both Amazon Bedrock surfaces, so an outage there is AWS's too.
_PROVIDER_SERVICES: Dict[str, tuple] = {
    "bedrock": ("Amazon Bedrock", "AWS"),
    "bedrock-responses": ("Amazon Bedrock", "AWS"),
    "mantle": ("Amazon Bedrock", "AWS"),
    "openai": ("OpenAI", "OpenAI"),
    "gemini": ("Google Gemini", "Google"),
}


def provider_unavailable_message(
    model_name: Optional[str] = None,
    provider: Optional[str] = None,
) -> str:
    """The reply a user gets when the model provider failed and retries ran out.

    The one copy for this case: the force-stop classifier in the agent's
    stream_processor and ``build_conversational_error_event`` both produce it,
    and the stream coordinator rebuilds it with the turn's model and provider
    once it knows them.

    It names the model and the service that runs it, says the fault is the
    provider's and not this app's or the user's, and leaves the raw provider
    error out: that text ("reached max retries: 1") read as if nothing had
    been retried, and it stays in the logs and the event's ``detail``. The
    copy says "this app" rather than a product name because other
    organizations deploy this stack under their own.

    Keeps the leading "⚠️": the coordinator passes a message with it through
    unwrapped instead of adding a second generic header.

    Args:
        model_name: Display name of the turn's model, if known.
        provider: The model's ``ModelProvider`` value, if known.
    """
    subject = model_name.strip() if model_name and model_name.strip() else "This model"
    service = _PROVIDER_SERVICES.get((provider or "").lower())
    if service:
        name, owner = service
        what_failed = (
            f"{name}, the {owner} service that runs this model, returned a "
            f"service error. This is a problem on {owner}'s side"
        )
    else:
        what_failed = (
            "The service that runs this model returned a service error. "
            "This is a problem on the provider's side"
        )
    return (
        f"⚠️ **{subject} isn't responding right now**\n\n"
        f"{what_failed}, not with this app or your message. It was already "
        "retried automatically.\n\n"
        "Send your message again in a moment, or switch models if it keeps "
        "happening."
    )


# The two wordings of a Bedrock read timeout (`RETRY_READ_TIMEOUT`). botocore
# raises its own `ReadTimeoutError` ("Read timeout on endpoint URL: ...") when
# the response never opens. Once the stream is open, botocore's `EventStream`
# iterates the raw urllib3 stream unwrapped, so the error is urllib3's
# ("AWSHTTPSConnectionPool(host=...): Read timed out."). The mid-stream form is
# the one prod hit: until PR 1890 asked for `display: "summarized"`, Opus 5.5
# thought with its default `display: "omitted"`, which sends no bytes while it
# reasons, and a long think on a large document ran past the old 120s timeout
# about 5 times a day in prod in 2026-10. A model whose thinking isn't
# streamed still can.
# It reached users as the raw "Agent force-stopped: ...: Read timed out."
_BEFORE_STREAM_READ_TIMEOUT_MARKER = "read timeout on endpoint url"
_MID_STREAM_READ_TIMEOUT_MARKER = "read timed out"


def model_read_timeout_phase(error_lower: str) -> Optional[str]:
    """Which kind of model read timeout a lowercased error string is, if any.

    Returns ``"before_stream"`` (botocore's wording: the response never
    opened), ``"mid_stream"`` (urllib3's: the stream opened, then went
    silent), or ``None`` for anything else.

    Args:
        error_lower: The error text, ALREADY lowercased by the caller.
    """
    if _BEFORE_STREAM_READ_TIMEOUT_MARKER in error_lower:
        return "before_stream"
    if _MID_STREAM_READ_TIMEOUT_MARKER in error_lower:
        return "mid_stream"
    return None


def is_model_read_timeout_error(error_lower: str) -> bool:
    """Whether a lowercased error string is a model read timeout.

    Args:
        error_lower: The error text, ALREADY lowercased by the caller.
    """
    return model_read_timeout_phase(error_lower) is not None


def model_read_timeout_message(raw: str) -> str:
    """User-facing copy for a model read timeout.

    Never retried (``TransientModelRetryStrategy`` excludes read timeouts:
    a retry would sit through the same silence, bill the input again and
    outlast app-api's proxy), so the copy does not claim a retry happened.
    """
    return (
        "⚠️ The model didn't send anything for several minutes, so I stopped "
        "waiting for it.\n\n"
        f"> {raw}\n\n"
        "This can happen when it is working through a very large request, "
        "such as a long document or a request for everything at once, before "
        "it starts writing. Send your message again, or ask for one part at a "
        "time."
    )


# Bedrock's wording when a model rejects a content block it has no modality
# for. Measured 2026-10-06 against `zai.glm-5` (a TEXT-only Converse model):
# "This model doesn't support documents." for pdf and txt document blocks, and
# "This model doesn't support the image content block" for images — the second
# has "the" between "support" and "image", so a bare "doesn't support image"
# substring never matched it.
# A model that reads images but refuses PDFs words it differently, measured
# 2026-12-01 against the GPT-6.2 family on bedrock-runtime: "The model
# 'openai.gpt-6.2-sol' does not support PDF input."
_UNSUPPORTED_DOCUMENT_MARKERS = (
    "doesn't support document",
    "does not support document",
    "does not support pdf",
    "doesn't support pdf",
)
_UNSUPPORTED_IMAGE_MARKERS = (
    "doesn't support image",
    "does not support image",
    "doesn't support the image",
    "does not support the image",
)


def unsupported_attachment_message(error_lower: str, raw: Optional[str] = None) -> Optional[str]:
    """User-facing copy for a model that rejected an attached file's modality,
    or ``None`` when the error is something else.

    The turn path normally keeps documents and images away from a model whose
    catalog row declares TEXT input only (``_adapt_attachments_for_model`` in
    ``inference_api/chat/routes.py``). This is the backstop for a model whose
    row is wrong or missing, and for history carried over from a model that
    could read them. It is matched on both error paths — a Strands
    ``force_stop`` and a raised exception — because which one a rejection
    arrives on depends on where in the call stack Strands surfaces it.

    Copy notes: deployment-agnostic — no brand names (model lineups change)
    and no UI affordance names (they drift).

    Args:
        error_lower: The error text, ALREADY lowercased by the caller.
        raw: The original error text, quoted under the headline when given.
            The message is persisted as the assistant's turn, so the quote is
            what tells the model on the next turn why this one failed.
    """
    if any(marker in error_lower for marker in _UNSUPPORTED_DOCUMENT_MARKERS):
        headline, advice = (
            "⚠️ The selected model can't read attached files.",
            "To work with this file, switch to a model that supports documents.",
        )
    elif any(marker in error_lower for marker in _UNSUPPORTED_IMAGE_MARKERS):
        headline, advice = (
            "⚠️ The selected model can't read attached images.",
            "To work with this image, switch to a model that supports images.",
        )
    else:
        return None
    quote = f"> {raw}\n\n" if raw else ""
    return f"{headline}\n\n{quote}{advice}"


# Bedrock's wording when a request carries more images or documents than the
# model takes in one call. strands-agents 1.70.0 (harness-sdk #6959) lists these
# in ``BEDROCK_CONTEXT_WINDOW_OVERFLOW_MESSAGES``, so they arrive as a
# ``ContextWindowOverflowException``; ``MediaLimitAwareConversationManager``
# re-raises them instead of trimming history.
_MEDIA_LIMIT_MARKERS = (
    "too much media",
    "too many images and documents",
    "image inputs but this model supports at most",
)


def is_media_limit_error(error_lower: str) -> bool:
    """Whether the (lowercased) error is a per-request media-count limit."""
    return any(marker in error_lower for marker in _MEDIA_LIMIT_MARKERS)


def media_limit_message(raw: str) -> str:
    """User-facing copy for a request over the model's image or document count."""
    return (
        "⚠️ This conversation has more images and files than the model can "
        "take in one request.\n\n"
        f"> {raw}\n\n"
        "Try attaching fewer files at once, or start a new conversation for "
        "the rest."
    )


def build_conversational_error_event(
    code: ErrorCode,
    error: Exception,
    session_id: Optional[str] = None,
    recoverable: bool = False,
    retry_after: Optional[int] = None
) -> ConversationalErrorEvent:
    """Build a conversational error event for streaming as an assistant message.

    Creates a user-friendly markdown message based on the error type.

    Args:
        code: Error code from ErrorCode enum
        error: The exception that occurred
        session_id: Optional session ID for context
        recoverable: Whether the client should retry
        retry_after: Optional seconds to wait before retry

    Returns:
        ConversationalErrorEvent ready for SSE streaming
    """
    error_str = str(error)

    # Build conversational messages based on error content
    # Parse common error patterns to provide helpful context
    error_lower = error_str.lower()

    if code == ErrorCode.MODEL_ERROR:
        if "accessdenied" in error_lower or "access denied" in error_lower:
            message = f"""⚠️ I don't have access to complete this request.

> {error_str}

This usually means the model or feature you're trying to use isn't available. Try selecting a different model."""

        elif "throttl" in error_lower or "rate limit" in error_lower:
            message = f"""⚠️ I'm receiving too many requests right now.

> {error_str}

Please wait a moment and try again."""

        else:
            message = f"""⚠️ I ran into a problem with the AI model.

> {error_str}

Please try again, or try a different approach."""

    elif code == ErrorCode.TOOL_ERROR:
        message = f"""🔧 I had trouble using one of my tools.

> {error_str}

Try rephrasing your request or asking me to complete the task a different way."""

    elif code == ErrorCode.TIMEOUT:
        message = """⏱️ Your request took too long to process.

Try breaking it into smaller parts or simplifying your query."""

    elif code == ErrorCode.SERVICE_UNAVAILABLE:
        message = """🔌 I'm temporarily unavailable.

Please wait a moment and try again."""

    elif code == ErrorCode.MAX_TOKENS:
        # Not rendered as a chat bubble — the frontend shows a compact
        # inline "response length limit reached" notice + Continue button
        # off the stream_error signal. Kept concise for logs / payload.
        message = (
            "The answer was cut off at the model's output limit. "
            "Continue picks up where it stopped."
        )

    elif code == ErrorCode.STREAM_ERROR:
        if "accessdenied" in error_lower or "access denied" in error_lower:
            message = f"""⚠️ I don't have access to complete this request.

> {error_str}

This usually means the model or feature you're trying to use isn't available. Try selecting a different model."""

        elif "unsupported model" in error_lower:
            message = f"""⚠️ The selected model doesn't support this request.

> {error_str}

Try selecting a different model, or check that prompt caching is supported."""

        elif "prompt caching" in error_lower:
            message = f"""⚠️ There was a problem with prompt caching.

> {error_str}

Try disabling prompt caching or selecting a model that supports it."""

        else:
            message = f"""⚠️ Something went wrong while processing your request.

> {error_str}

Please try again."""

    else:
        # Generic error message
        message = f"""⚠️ Something went wrong.

> {error_str}

Please try again."""

    # Override with specific actionable messages for known Bedrock errors
    # that can arrive as raw exceptions (not force_stop events) depending
    # on where in the call stack Strands surfaces them.
    #
    # Service-unavailable is checked here rather than inside one code branch
    # precisely because it arrives under several codes depending on where it
    # surfaces (MODEL_ERROR, STREAM_ERROR, AGENT_ERROR). In prod session
    # `5f34d2b0` it landed on the generic "I ran into a problem with the AI
    # model" text, which told the user nothing about the failure being
    # temporary. Reaching this point means the automatic retries were already
    # spent (see TransientModelRetryStrategy), so the copy says so.
    if is_service_unavailable_error(error_lower):
        message = provider_unavailable_message()
        recoverable = True

    if is_model_read_timeout_error(error_lower):
        message = model_read_timeout_message(error_str)
        recoverable = True

    if "duplicate document name" in error_lower or "can't contain duplicate document" in error_lower:
        message = (
            "⚠️ A file you attached has the same name as one already in this "
            "conversation's context.\n\n"
            "Try renaming the file before attaching it, or start a new "
            "conversation."
        )
        recoverable = True

    # A model with no modality for an attached file. Without this the raised
    # ValidationException reached the user as "I ran into a problem with the
    # AI model" plus the raw AWS text. Not recoverable: the same request fails
    # the same way until the model or the attachment changes.
    unsupported = unsupported_attachment_message(error_lower, raw=error_str)
    if unsupported:
        message = unsupported
        recoverable = False

    # Not recoverable: history counts toward the limit too, so a resend fails
    # the same way until the attachments change.
    if is_media_limit_error(error_lower):
        message = media_limit_message(error_str)
        recoverable = False

    # Only while the outage copy survived the more specific checks above: a
    # message they replaced is not a provider outage, and must not get the
    # client's "Try again" row.
    if message == provider_unavailable_message():
        code = ErrorCode.PROVIDER_UNAVAILABLE

    # Permanent, unlike an outage: the same model fails the same way for good.
    if is_model_end_of_life_error(error_lower):
        code = ErrorCode.MODEL_END_OF_LIFE
        message = model_end_of_life_message()
        recoverable = False

    # By type, and last: the reason names an AWS error code that the text
    # matches above would read as a model provider outage.
    if isinstance(error, MemoryReadFailed):
        code = ErrorCode.SERVICE_UNAVAILABLE
        message = CONVERSATION_UNREADABLE_MESSAGE
        recoverable = True

    metadata: Dict[str, Any] = {}
    if session_id:
        metadata["session_id"] = session_id
    if code == ErrorCode.MAX_TOKENS:
        # Machine-readable hint so the frontend can offer a "Continue"
        # affordance without parsing the human-readable message.
        metadata["error_kind"] = "max_tokens"
    if code == ErrorCode.PROVIDER_UNAVAILABLE:
        metadata["error_kind"] = "provider_unavailable"
    if code == ErrorCode.MODEL_END_OF_LIFE:
        metadata["error_kind"] = "model_end_of_life"

    return ConversationalErrorEvent(
        code=code,
        message=message,
        recoverable=recoverable,
        retry_after=retry_after,
        metadata=metadata if metadata else None
    )
