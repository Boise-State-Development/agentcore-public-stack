"""What an inbox row pushes: its urgency, its text and its APNs request.

docs/specs/push-notifications.md §3.3 and §4. Pure functions over the stored
row, so the bell's badge rule can share :func:`urgency_for` and the tests need
no AWS.

**Text comes from display fields only** (§2): a schedule's label, an Agent's
display name or a project's name, plus a fixed phrase per kind. Never a
model-written title (``agent_item``'s ``title``), a tool's name or arguments, or
conversation text, so nothing a run read or wrote passes through Apple's push
service.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from apis.shared.notifications.models import Notification

NOW = "now"
TODAY = "today"
FYI = "fyi"
URGENCIES = (NOW, TODAY, FYI)

#: The category whose Approve and Decline actions the app registers (§5.3).
APPROVAL_CATEGORY = "AGENT_APPROVAL"

#: A label is the user's own name for a schedule; cut so a long one can't crowd the alert.
LABEL_MAX_CHARS = 60

#: How long APNs keeps trying a device that's offline, for a row with no expiry of its own.
DEFAULT_EXPIRY_SECONDS = 24 * 3600

_FIXED_URGENCY: Dict[str, str] = {
    "agent_needs_approval": NOW,
    "agent_needs_input": NOW,
    "handoff_needs_input": TODAY,
}

#: Kinds whose writer sets ``payload.urgency``; ``today`` when it didn't.
_PAYLOAD_URGENCY = frozenset({"agent_item", "connection_expiring", "schedule_paused"})

#: A paused run: the push expires with the pause.
_NEEDS_KINDS = frozenset({"agent_needs_approval", "agent_needs_input"})


def urgency_for(kind: str, payload: Mapping[str, Any]) -> str:
    """The row's urgency: fixed for a few kinds, the payload's for the watcher kinds, else ``fyi``."""
    fixed = _FIXED_URGENCY.get(kind)
    if fixed:
        return fixed
    if kind in _PAYLOAD_URGENCY:
        value = payload.get("urgency")
        return value if value in URGENCIES else TODAY
    return FYI


def _clip(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text if len(text) <= LABEL_MAX_CHARS else text[: LABEL_MAX_CHARS - 1].rstrip() + "…"


def _prompt_count(payload: Mapping[str, Any]) -> int:
    prompts = payload.get("prompts")
    return len(prompts) if isinstance(prompts, list) else 0


def alert_text(notification: Notification) -> tuple[str, str]:
    """``(title, body)`` for the lock screen."""
    kind = notification.kind
    payload = notification.payload or {}
    label = _clip(payload.get("label")) or "Scheduled run"

    if kind == "agent_needs_approval":
        count = _prompt_count(payload)
        return label, (f"Waiting for you: approve {count} tool calls" if count > 1 else "Waiting for you: approve a tool call")
    if kind == "agent_needs_input":
        return label, "Waiting for your answer"
    if kind == "agent_item":
        return label, "Found something new"
    if kind == "schedule_paused":
        return label, "Stopped running"
    if kind == "connection_expiring":
        return "Scheduled runs", "Sign in soon to keep your scheduled runs going"
    if kind in ("handoff_needs_input", "handoff_done", "handoff_stopped"):
        agent = _clip(payload.get("agentName")) or "Handoff"
        body = {
            "handoff_needs_input": "Waiting for your answer",
            "handoff_done": "Finished",
            "handoff_stopped": "Stopped",
        }[kind]
        return agent, body
    return _clip(notification.project_name) or "Inbox", "You have a new notification"


def _epoch(value: Any) -> Optional[int]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def answerable_on_lock_screen(notification: Notification) -> bool:
    """One tool approval the run can still take: the only prompt a notification action answers.

    Never a standing thread's task (its row names a ``handoffId``): chief-of-staff-thread.md
    §9.6 keeps tasks off the lock screen, so they are answered in the app.
    """
    payload = notification.payload or {}
    if notification.kind != "agent_needs_approval" or payload.get("answerable") is not True:
        return False
    if payload.get("handoffId"):
        return False
    prompts = payload.get("prompts")
    return isinstance(prompts, list) and len(prompts) == 1


@dataclass(frozen=True)
class ApnsRequest:
    """Everything APNs needs except the device token and the provider token."""

    headers: Dict[str, str]
    body: Dict[str, Any] = field(default_factory=dict)


def build_request(
    notification: Notification,
    *,
    urgency: str,
    badge: int,
    bundle_id: str,
    now: Optional[float] = None,
) -> ApnsRequest:
    """The APNs request for one row (§4). ``now`` is for tests."""
    payload = notification.payload or {}
    title, body = alert_text(notification)
    current = int(time.time() if now is None else now)

    aps: Dict[str, Any] = {
        "alert": {"title": title, "body": body},
        "badge": max(0, int(badge)),
        "sound": "default",
        # Set from the start so a Notification Service Extension (§5.5) can rewrite the
        # alert on the device later, with no change here.
        "mutable-content": 1,
    }
    thread = payload.get("scheduleId") or payload.get("handoffId") or notification.project_id
    if isinstance(thread, str) and thread:
        aps["thread-id"] = thread
    if answerable_on_lock_screen(notification):
        aps["category"] = APPROVAL_CATEGORY
    if urgency == NOW:
        aps["interruption-level"] = "time-sensitive"

    expires = _epoch(payload.get("expiresAt")) if notification.kind in _NEEDS_KINDS else None
    if expires is None or expires <= current:
        expires = current + DEFAULT_EXPIRY_SECONDS

    custom: Dict[str, Any] = {
        "aps": aps,
        "notificationId": notification.notification_id,
        "kind": notification.kind,
    }
    session_id = payload.get("sessionId") or payload.get("targetSessionId")
    if isinstance(session_id, str) and session_id:
        custom["sessionId"] = session_id

    headers = {
        "apns-topic": bundle_id,
        "apns-push-type": "alert",
        "apns-priority": "10" if urgency == NOW else "5",
        # A stream retry re-sends the same row; the device replaces the first copy.
        "apns-collapse-id": notification.notification_id[:64],
        "apns-expiration": str(expires),
    }
    return ApnsRequest(headers=headers, body=custom)
