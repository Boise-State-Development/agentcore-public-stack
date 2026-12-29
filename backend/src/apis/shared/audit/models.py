"""Audit record model — the durable answer to "who changed this?".

`admin_service` has emitted structured log records on every role mutation since
before delegated admin scopes existed. Those are log lines: no retention
guarantee, no before/after values, and nothing an admin can read from the
console. With a single superuser that was tolerable. Once admin power can be
*delegated* (`docs/specs/granular-admin-permissions.md`), "which admin granted
this, and when?" becomes a question the platform has to be able to answer.

**Scoped to what changed.** `before`/`after` carry only the fields a mutation
actually touched, not whole role snapshots. A role definition with a wildcard
tool grant and a full model list is large, and two copies of it per update would
push items toward the 400KB DynamoDB ceiling for no investigative gain — the
question is always "what changed", never "what did the whole record look like".

**Denied attempts are recorded too.** `outcome` exists because a delegated admin
who *tries* to escalate is more interesting than one who succeeds, and the
write-through guard (`RoleMutationForbidden`) is the only place that signal
exists.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from apis.shared.timestamps import utc_now_iso

# Audit records expire a year out. Long enough to cover an academic year — the
# window in which "who granted this access last fall?" is a real question — and
# bounded so the table does not grow without end.
RETENTION_DAYS = 365


class AuditAction:
    """The closed set of audited actions.

    Deliberately a flat constant namespace rather than an Enum: these strings are
    persisted, queried, and rendered, so a value that drifts is a broken history.
    Adding one is a code change with a test, which is the point.

    **There is no ``tool_granted`` / ``skill_granted`` action, on purpose.** The
    spec counted eight log emission points and expected eight record types, but
    four of them — `add_tool_to_role`, `remove_tool_from_role`, and the skill
    pair — are thin wrappers that build an ``AppRoleUpdate`` and delegate to
    `update_role`. So does the write-through path the tools/models/skills admin
    pages use (`ToolService._add_tool_to_role`). Emitting a record from the
    wrapper *and* from `update_role` would write two rows for one mutation and
    make every grant look like it happened twice. `ROLE_UPDATED` already carries
    an exact ``granted_tools`` / ``granted_skills`` before/after, which is the
    same information without the double-count.
    """

    ROLE_CREATED = "app_role.created"
    ROLE_UPDATED = "app_role.updated"
    ROLE_DELETED = "app_role.deleted"
    ROLE_SYNCED = "app_role.synced"
    # A mutation the write-through guard refused — a delegated admin attempting
    # to reach a protected or scope-bearing role. Rarer than the rest and more
    # interesting than all of them.
    ROLE_MUTATION_DENIED = "app_role.mutation_denied"

    # Shared Projects (shared-projects §9.4), target ``project``. Only actions
    # something records are listed; each phase adds the actions it emits.
    # ``tools_updated``/``skills_updated`` are a project's own bindings, not role
    # grants, so the note above does not apply.
    PROJECT_CREATED = "project.created"
    PROJECT_UPDATED = "project.updated"
    PROJECT_ARCHIVED = "project.archived"
    PROJECT_RESTORED = "project.restored"
    PROJECT_DELETED = "project.deleted"
    PROJECT_TRANSFERRED = "project.transferred"
    PROJECT_MEMBER_ADDED = "project.member_added"
    PROJECT_MEMBER_ROLE_CHANGED = "project.member_role_changed"
    PROJECT_MEMBER_REMOVED = "project.member_removed"
    PROJECT_INSTRUCTIONS_UPDATED = "project.instructions_updated"
    PROJECT_MODEL_UPDATED = "project.model_updated"
    PROJECT_TOOLS_UPDATED = "project.tools_updated"
    PROJECT_SKILLS_UPDATED = "project.skills_updated"
    PROJECT_KNOWLEDGE_ADDED = "project.knowledge_added"
    PROJECT_KNOWLEDGE_REMOVED = "project.knowledge_removed"
    PROJECT_TASK_SHARED = "project.task_shared"
    PROJECT_TASK_UNSHARED = "project.task_unshared"
    PROJECT_MEMORY_PROPOSED = "project.memory_proposed"
    PROJECT_MEMORY_PROPOSAL_APPROVED = "project.memory_proposal_approved"
    PROJECT_MEMORY_PROPOSAL_REJECTED = "project.memory_proposal_rejected"
    PROJECT_MEMORY_EDITED = "project.memory_edited"
    PROJECT_MEMORY_DELETED = "project.memory_deleted"
    PROJECT_OUTPUT_SHARED = "project.output_shared"
    PROJECT_OUTPUT_REMOVED = "project.output_removed"
    PROJECT_MEMORY_MAINTENANCE_STARTED = "project.memory_maintenance_started"
    PROJECT_SCHEDULE_CREATED = "project.schedule_created"
    PROJECT_SCHEDULE_UPDATED = "project.schedule_updated"
    PROJECT_SCHEDULE_PAUSED = "project.schedule_paused"
    PROJECT_SCHEDULE_RESUMED = "project.schedule_resumed"
    PROJECT_SCHEDULE_DELETED = "project.schedule_deleted"

    # Direct user grants (``apis/shared/rbac/user_grant_admin_service.py``),
    # target ``user_grant`` keyed by the user id. One record per PUT with the
    # three lists' before/after, one per DELETE — the grant is its own record,
    # not a role edit, so the no-double-count note above does not apply.
    USER_GRANT_UPDATED = "user_grant.updated"
    USER_GRANT_DELETED = "user_grant.deleted"

    # Quota requests and extensions (docs/specs/quota-requests-and-extensions.md
    # §11.2), targets ``quota_request`` / ``quota_extension`` keyed by id. A
    # user's own submission is not an admin mutation; the request row is its
    # record. ``mutation_denied`` is a refused self-decision.
    QUOTA_REQUEST_APPROVED = "quota_request.approved"
    QUOTA_REQUEST_DENIED = "quota_request.denied"
    QUOTA_REQUEST_INFO_REQUESTED = "quota_request.info_requested"
    QUOTA_REQUEST_MUTATION_DENIED = "quota_request.mutation_denied"
    QUOTA_EXTENSION_CREATED = "quota_extension.created"
    QUOTA_EXTENSION_REVOKED = "quota_extension.revoked"
    # A closed chargeback period recalculated (§9.4), target ``quota_period``
    # keyed by ``YYYY-MM``, with the per-fund totals before and after.
    QUOTA_PERIOD_RECLOSED = "quota_period.reclosed"

    # AWS Limits (GitHub issue #12), target ``aws_limit_request`` keyed by the
    # Service Quotas request id. AWS records the app-api task role as the
    # requester, so this record is the only trace of which admin asked; the
    # increase history joins on it.
    AWS_LIMIT_INCREASE_REQUESTED = "aws_limit.increase_requested"

    # Skills (docs/specs/agentskills-conformance.md §6.5), target ``skill`` keyed
    # by the skill id, written for both tiers: a user's own skill can run in other
    # people's sessions through a shared Agent or project, so its author's edits
    # are as worth answering "who changed this?" for as an admin's. ``imported``
    # creates a skill from a bundle and ``refreshed`` re-imports into one. The
    # Runtime writes the ``my_skill_*`` tool edits and ``script_run``. Ids and
    # hashes only (``apis/shared/skills/audit.py``), never instruction text.
    SKILL_CREATED = "skill.created"
    SKILL_UPDATED = "skill.updated"
    SKILL_IMPORTED = "skill.imported"
    SKILL_REFRESHED = "skill.refreshed"
    SKILL_RESTORED = "skill.restored"
    SKILL_DELETED = "skill.deleted"
    SKILL_EXPORTED = "skill.exported"
    SKILL_SCRIPT_RUN = "skill.script_run"
    # Who allowed a skill's scripts to run for other people (skill-code-sandbox
    # §8, §9), target ``skill``: a review recorded for an Agent or project at a
    # script-set hash, one withdrawn (the skill unbound), and the author's or an
    # admin's switch. Ids and hashes only.
    SKILL_SCRIPTS_REVIEWED = "skill.scripts_reviewed"
    SKILL_SCRIPTS_REVIEW_WITHDRAWN = "skill.scripts_review_withdrawn"
    SKILL_SCRIPTS_SWITCHED = "skill.scripts_switched"

    # ``run_code`` (docs/specs/skill-code-sandbox.md §8), target
    # ``conversation`` keyed by the session id: Python the model wrote, run in
    # the isolated sandbox. The code's hash and size, never its text. A skill
    # script run through ``run_code`` writes ``skill.script_run`` instead.
    SANDBOX_CODE_RUN = "sandbox.code_run"

    # Task models (docs/specs/admin-model-assignments.md §4.5), target ``task_model``
    # keyed by the slot (``session_title``, ``compaction_summary``, ...). One record per
    # set or clear, with the model id and effort before and after.
    TASK_MODEL_UPDATED = "task_model.updated"

    # Compaction settings (docs/specs/compaction-threshold-settings.md §3.5), target
    # ``compaction_settings``, one deployment-wide item. ``before``/``after`` hold the
    # default level, the user-choice rules and any advanced numbers.
    COMPACTION_SETTINGS_UPDATED = "compaction_settings.updated"

    # Signed-in apps and terminals (docs/specs/native-app-auth.md D9), target
    # ``user`` keyed by the user id: an admin signed all of a user's native-app
    # and terminal sessions out. ``after`` holds the count and whether the
    # user's headless grant kept a token. A user signing out their own device
    # is not an admin mutation and writes no record.
    USER_DEVICES_REVOKED = "user.devices_revoked"
    # An admin suspended or unsuspended a user (GitHub issue #797), target
    # ``user`` keyed by the user id. A suspended user's API key is refused by
    # every key route. ``before``/``after`` hold the status; a call that changes
    # nothing (already suspended) writes no record.
    USER_SUSPENDED = "user.suspended"
    USER_UNSUSPENDED = "user.unsuspended"

    # Personal-assistant blueprints (docs/specs/personal-assistants.md §3.3), target
    # ``personal_assistant_blueprint`` keyed by the blueprint id. Ids, version numbers,
    # field names and content hashes only, never instruction text.
    PERSONAL_ASSISTANT_BLUEPRINT_CREATED = "personal_assistant.blueprint_created"
    PERSONAL_ASSISTANT_BLUEPRINT_UPDATED = "personal_assistant.blueprint_updated"
    PERSONAL_ASSISTANT_BLUEPRINT_PUBLISHED = "personal_assistant.blueprint_published"
    PERSONAL_ASSISTANT_ROLES_CHANGED = "personal_assistant.roles_changed"

    # A model whose provider keeps conversations for review was put in users'
    # reach (``apis/shared/models/data_handling.py``): enabled, or marked while
    # enabled. Target ``managed_model`` keyed by the catalog row id; ``after``
    # carries the notice digest the admin acknowledged.
    MANAGED_MODEL_PROVIDER_REVIEW_ENABLED = "managed_model.provider_review_enabled"


ALL_ACTIONS: frozenset[str] = frozenset(
    v for k, v in vars(AuditAction).items() if not k.startswith("_") and isinstance(v, str)
)


class AuditOutcome:
    ALLOWED = "allowed"
    DENIED = "denied"


TARGET_APP_ROLE = "app_role"
TARGET_PROJECT = "project"
TARGET_USER_GRANT = "user_grant"
TARGET_QUOTA_REQUEST = "quota_request"
TARGET_QUOTA_EXTENSION = "quota_extension"
TARGET_QUOTA_PERIOD = "quota_period"
TARGET_AWS_LIMIT_REQUEST = "aws_limit_request"
TARGET_SKILL = "skill"
TARGET_CONVERSATION = "conversation"
TARGET_TASK_MODEL = "task_model"
TARGET_COMPACTION_SETTINGS = "compaction_settings"
TARGET_USER = "user"
TARGET_PERSONAL_ASSISTANT_BLUEPRINT = "personal_assistant_blueprint"
TARGET_MANAGED_MODEL = "managed_model"


@dataclass
class AuditRecord:
    """One durable record of an administrative mutation."""

    action: str
    actor_user_id: str
    actor_email: str
    target_type: str
    target_id: str

    outcome: str = AuditOutcome.ALLOWED
    # Field names the mutation touched. Redundant with `before`/`after` keys,
    # but kept so the console can render a summary without unpacking both.
    changes: List[str] = field(default_factory=list)
    before: Dict[str, Any] = field(default_factory=dict)
    after: Dict[str, Any] = field(default_factory=dict)
    # Set on a denied attempt — why the guard refused.
    reason: Optional[str] = None

    audit_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: str = field(default_factory=utc_now_iso)

    # ------------------------------------------------------------------
    # Key construction
    #
    # Kept on the model rather than the repository because the console reads
    # these back and the shapes have to agree; a reader that builds keys a
    # different way silently returns nothing.
    # ------------------------------------------------------------------

    @property
    def pk(self) -> str:
        return f"AUDIT#{self.target_type}#{self.target_id}"

    @property
    def sk(self) -> str:
        # Timestamp first so a range query on the target is chronological; the
        # id suffix keeps two mutations in the same millisecond distinct.
        return f"{self.timestamp}#{self.audit_id}"

    @property
    def actor_pk(self) -> str:
        return f"ACTOR#{self.actor_user_id}"

    @property
    def recent_pk(self) -> str:
        """Month-sharded partition for the "recent activity" feed.

        A single ``AUDIT#ALL`` partition would collect every write on the
        platform forever, which is the textbook hot-partition shape. Sharding by
        month keeps writes spread and still lets the console page a useful unit —
        and a month boundary is a natural "load older" step for the UI.
        """
        return f"AUDIT#{self.timestamp[:7]}"  # YYYY-MM

    def expires_at(self) -> int:
        """Epoch seconds for the DynamoDB TTL attribute."""
        try:
            written = datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        except ValueError:
            written = datetime.now(timezone.utc)
        if written.tzinfo is None:
            written = written.replace(tzinfo=timezone.utc)
        return int((written + timedelta(days=RETENTION_DAYS)).timestamp())

    def to_item(self) -> Dict[str, Any]:
        """Serialize for DynamoDB."""
        item: Dict[str, Any] = {
            "PK": self.pk,
            "SK": self.sk,
            "GSI1PK": self.actor_pk,
            "GSI1SK": self.sk,
            "GSI2PK": self.recent_pk,
            "GSI2SK": self.sk,
            "auditId": self.audit_id,
            "timestamp": self.timestamp,
            "action": self.action,
            "actorUserId": self.actor_user_id,
            "actorEmail": self.actor_email,
            "targetType": self.target_type,
            "targetId": self.target_id,
            "outcome": self.outcome,
            "changes": self.changes,
            "expiresAt": self.expires_at(),
        }
        # Omit empty maps rather than storing {} — an absent key reads as "no
        # payload" on the console side without a special case for either.
        if self.before:
            item["before"] = self.before
        if self.after:
            item["after"] = self.after
        if self.reason:
            item["reason"] = self.reason
        return item

    @classmethod
    def from_item(cls, item: Dict[str, Any]) -> "AuditRecord":
        record = cls(
            action=item.get("action", ""),
            actor_user_id=item.get("actorUserId", ""),
            actor_email=item.get("actorEmail", ""),
            target_type=item.get("targetType", ""),
            target_id=item.get("targetId", ""),
            outcome=item.get("outcome", AuditOutcome.ALLOWED),
            changes=list(item.get("changes", []) or []),
            before=dict(item.get("before", {}) or {}),
            after=dict(item.get("after", {}) or {}),
            reason=item.get("reason"),
        )
        # Identity comes from the stored row, not a fresh default.
        record.audit_id = item.get("auditId", record.audit_id)
        record.timestamp = item.get("timestamp", record.timestamp)
        return record

    def to_response(self) -> Dict[str, Any]:
        """camelCase projection for the admin API."""
        payload: Dict[str, Any] = {
            "auditId": self.audit_id,
            "timestamp": self.timestamp,
            "action": self.action,
            "actorUserId": self.actor_user_id,
            "actorEmail": self.actor_email,
            "targetType": self.target_type,
            "targetId": self.target_id,
            "outcome": self.outcome,
            "changes": self.changes,
            "before": self.before,
            "after": self.after,
        }
        if self.reason:
            payload["reason"] = self.reason
        return payload
