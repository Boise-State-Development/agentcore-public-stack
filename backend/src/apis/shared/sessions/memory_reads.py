"""Tell a failed AgentCore Memory read apart from an empty conversation.

The Memory SDK's ``read_agent`` and ``list_messages`` catch every exception, log
it, and return ``None`` / ``[]``: exactly what a conversation with nothing saved
returns (bedrock-agentcore-sdk-python #786). A turn that hits a throttle or a
lost permission then answers as if the conversation were new, and the restore
writes a fresh agent record over the saved one.

:func:`checked_read` runs such a read and raises :class:`MemoryReadFailed` when
the ``ListEvents`` call underneath failed, whatever the SDK returned. A read
that succeeded and found nothing is still an empty conversation. It adds no call
and no retry: botocore has already spent its own retries on a throttle.

Delete this once the pinned SDK raises on its own (its PR #787).
"""

from __future__ import annotations

import threading
from typing import Any, Callable, List, Optional, TypeVar

from botocore.exceptions import BotoCoreError, ClientError

from apis.shared.errors import MemoryReadFailed

T = TypeVar("T")

#: Memory's answer for a session it has never seen: nothing is saved.
_NOT_FOUND = "ResourceNotFoundException"
#: The request itself is wrong (an id Memory can't address), so trying again
#: can't help and "try again" would be the wrong thing to say.
_INVALID = "ValidationException"

_INSTALL_LOCK = threading.Lock()


def _error_code(error: BaseException) -> str:
    response = getattr(error, "response", None) or {}
    return str((response.get("Error") or {}).get("Code") or "")


class _RecordingListEvents:
    """``MemoryClient.list_events`` that remembers a failure for the caller.

    Per thread: the turn's message count reads the same manager on a worker
    while other reads run, and must not see their failures.
    """

    def __init__(self, inner: Callable[..., Any]) -> None:
        self._inner = inner
        self._local = threading.local()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return self._inner(*args, **kwargs)
        except Exception as error:
            failures: Optional[List[Exception]] = getattr(self._local, "failures", None)
            if failures is not None:
                failures.append(error)
            raise

    def watch(self, read: Callable[..., T], *args: Any, **kwargs: Any) -> "tuple[T, List[Exception]]":
        failures: List[Exception] = []
        self._local.failures = failures
        try:
            return read(*args, **kwargs), failures
        finally:
            self._local.failures = None


def _recorder(memory_client: Any) -> _RecordingListEvents:
    with _INSTALL_LOCK:
        current = memory_client.list_events
        if not isinstance(current, _RecordingListEvents):
            current = _RecordingListEvents(current)
            memory_client.list_events = current
        return current


def checked_read(session_manager: Any, read: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """``read(*args, **kwargs)``, or :class:`MemoryReadFailed` if Memory could not be read.

    ``read`` is, or calls, one of ``session_manager``'s SDK reads on this thread.
    """
    memory_client = getattr(session_manager, "memory_client", None)
    if memory_client is None:
        return read(*args, **kwargs)
    try:
        result, failures = _recorder(memory_client).watch(read, *args, **kwargs)
    except (BotoCoreError, ClientError) as error:
        # A read the SDK does not swallow (``read_session``).
        if _error_code(error) in (_NOT_FOUND, _INVALID):
            raise
        raise MemoryReadFailed(_error_code(error) or type(error).__name__) from error
    for error in failures:
        if _error_code(error) != _NOT_FOUND:
            raise MemoryReadFailed(_error_code(error) or type(error).__name__) from error
    return result
