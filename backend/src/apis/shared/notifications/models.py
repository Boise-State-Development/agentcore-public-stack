"""Notification rows.

``PK=INBOX#{email}  SK=NOTIF#{notificationId}`` on the projects table, whose
``ttl`` attribute expires them after ``RETENTION_DAYS``.

Keyed by **email**, not the spec's ``USER#{userId}``: project membership is
email-keyed so that people who have never signed in can be added, and those are
exactly the people an invitation is for. A user id would leave their
invitation with no address until after they had found the project some other way.

``notificationId`` starts with a zero-padded millisecond timestamp, so the sort
key orders the inbox newest-last and the id is safe in a URL path.
"""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

RETENTION_DAYS = 90

NotificationKind = Literal[
    "project_invited",
    "project_role_changed",
    "project_removed",
    "project_ownership_transferred",
    "project_archived",
    "project_restored",
    "project_member_left",
    "project_task_shared",
    "project_proposal_pending",
    "project_proposal_decided",
    "project_memory_maintenance",
    # A project schedule stopped running (3.2): payload {scheduleId, label, reason,
    # createdBy}. ``reason`` is a run_block_reason code, a worker pause reason, or
    # "paused_by_editor" / "deleted" when someone else stopped it.
    "project_schedule_paused",
    # A personal schedule stopped running on its own (proactive-agent-gaps slice 0):
    # payload {scheduleId, label, reason}, ``reason`` a scheduled-runs pause code.
    # Written with no actor: the recipient is the schedule's owner.
    "schedule_paused",
    # A quiet watcher found something new (quiet-watcher spec §3.3): one per new item, payload
    # {scheduleId, runId, sessionId, label, title, urgency, key}, never the item's summary.
    # Written with no actor: the recipient is the schedule's owner.
    "agent_item",
    # A watcher suggests new standing instructions (proactive-trust §3.3): payload {scheduleId,
    # suggestionId, runId, label}, never the text, which stays on the schedule's SCHEDFEEDBACK#
    # item until the user accepts or dismisses it. ``fyi``. Written with no actor.
    "agent_suggestion",
    # A scheduled run paused on the user (answer-from-inbox spec §3.3): one per pause, payload
    # {scheduleId, runId, runFinishedAt, sessionId, label, expiresAt, answerable,
    # prompts: [{interruptId, kind, toolName?, serverName?, headline?}]}, at most 5 prompts and
    # never tool input, options, fields or answers. ``agent_needs_approval`` when every prompt is
    # a tool approval. Written with no actor: the recipient is the schedule's owner.
    "agent_needs_approval",
    "agent_needs_input",
    # The owner's headless grant lapses soon (proactive-trust §5.1): payload {scope: "grant",
    # expiresAt, scheduleCount}. One per grant epoch (login), written by the scheduled-runs
    # worker after a run; marked read once a re-pin moves the expiry past the warning window.
    "connection_expiring",
    # Quota requests and extensions (quota-requests spec §11.1). Not project
    # events: projectId is unset and the payload carries the ids.
    "quota_request_submitted",
    "quota_request_decided",
    "quota_request_info_requested",
    "quota_extension_granted",
    "quota_extension_revoked",
    # Handoffs (agent-handoffs-and-consults §4.3, PR-0.3b), written by the Runtime after a
    # target's turn: payload {handoffId, sourceSessionId, targetSessionId, agentId, agentName,
    # sourceTitle}, never request or conversation text. Recipient and actor are the same user.
    "handoff_needs_input",
    "handoff_done",
    "handoff_stopped",
]


ResolutionState = Literal["applying", "answered", "answered_elsewhere", "expired", "retry"]


class NotificationResolution(BaseModel):
    """How a needs-user row was settled (answer-from-inbox spec §3.3). Absent while it waits.

    A top-level attribute beside the payload, so the payload stays as written.
    """

    model_config = ConfigDict(populate_by_name=True)

    state: ResolutionState
    decision: Optional[Literal["approved", "declined", "answered", "skipped"]] = None
    outcome: Optional[Literal["finished", "waiting_again", "failed"]] = None
    at: str
    resume_run_id: Optional[str] = Field(None, alias="resumeRunId")
    # Set by the scheduled-runs worker as it starts the resume (§3.5): a retried event that
    # finds it set spends no second model call, and a claim is stale 16 minutes after it.
    worker_started_at: Optional[str] = Field(None, alias="workerStartedAt")
    # Why the Runtime refused a resume the pre-check let through, e.g. ``unknown_interrupt``.
    reason: Optional[str] = None


class Notification(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    notification_id: str = Field(..., alias="notificationId")
    recipient_email: str = Field(..., alias="recipientEmail")
    kind: NotificationKind
    project_id: Optional[str] = Field(None, alias="projectId")
    project_name: Optional[str] = Field(None, alias="projectName")
    actor_email: Optional[str] = Field(None, alias="actorEmail")
    payload: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(..., alias="createdAt")
    read_at: Optional[str] = Field(None, alias="readAt")
    resolution: Optional[NotificationResolution] = None
    # The user's mark on an ``agent_item`` row (proactive-trust §3.2), set only through
    # ``POST /notifications/{id}/feedback``. Absent until they give one.
    feedback: Optional[Literal["useful", "not_useful"]] = None
    feedback_at: Optional[str] = Field(None, alias="feedbackAt")
    # The run of a morning brief that listed this ``agent_item`` row and marked it read
    # (hold-for-brief-and-daily-limit.md §3.4). Set only on a row still unread when the brief
    # notified, so it tells a row the brief closed from one the user opened.
    covered_by: Optional[str] = Field(None, alias="coveredBy")
