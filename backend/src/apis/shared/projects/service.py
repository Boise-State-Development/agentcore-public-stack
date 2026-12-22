"""Shared Projects service: permissions and orchestration (shared-projects §3.1, §5).

Every operation resolves the caller's project role first, through the same
:func:`~apis.shared.projects.access.resolve_project_role` the harness Agent uses,
so a project and its harness can never disagree about who may do what.

Roles:

  - **owner** (on META) — everything, including settings, archive/purge and transfer.
  - **editor** — edit the project; manage members (never the owner) while
    ``settings.editorsManageMembers`` is on, which is the default.
  - **viewer** — read.

A caller with no role gets "not found", never "forbidden": whether a project id
exists is not something a non-member is told.

An archived project is read-only. The only write it accepts is the owner
restoring it, and only an archived project can be purged — archive first, so a
delete is always two deliberate steps.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from apis.shared.audit import TARGET_PROJECT, AuditAction, AuditRecord, AuditService, get_audit_service
from apis.shared.auth.models import User
from apis.shared.directory import DirectoryAdapter, DirectoryPerson, get_directory
from apis.shared.notifications import NotificationKind, NotificationService
from apis.shared.timestamps import utc_now_iso

from .access import resolve_project_role
from .harness import AssistantsHarnessGateway, HarnessGateway
from .memory import MemorySpacesGateway, ProjectMemoryGateway
from .models import (
    ROLE_RANK,
    MemberRole,
    Project,
    ProjectMember,
    ProjectRole,
    ProjectSettings,
    ProjectStatus,
    SharedTask,
    normalize_email,
)
from .repository import ProjectRepository, ProjectWriteConflict
from .schedules import (
    REASON_MEMBER_REMOVED,
    REASON_NOT_EDITOR,
    REASON_PROJECT_ARCHIVED,
    ProjectSchedules,
)

logger = logging.getLogger(__name__)

NAME_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 2000
MAX_EMAILS_PER_REQUEST = 200
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ProjectError(RuntimeError):
    """Base error; routes map it to 400."""


class ProjectNotFoundError(ProjectError):
    """404 — also what a non-member is told about a project that exists."""


class ProjectPermissionError(ProjectError):
    """403 — a member whose role is too low."""


class ProjectConflictError(ProjectError):
    """409 — archived, full, raced, or a transition the state does not allow."""


def max_members() -> int:
    """Membership cap per project (``PROJECTS_MAX_MEMBERS``, default 200)."""
    try:
        return max(1, int(os.environ.get("PROJECTS_MAX_MEMBERS", "200")))
    except ValueError:
        return 200


def editors_manage_members_default() -> bool:
    """Default for a new project's ``editorsManageMembers`` (default on)."""
    return os.environ.get("PROJECTS_EDITORS_MANAGE_MEMBERS_DEFAULT", "").strip().lower() != "false"


def is_valid_email(email: str) -> bool:
    """The shape check every invite path applies (not deliverability)."""
    return bool(_EMAIL_RE.match(email))


def _new_project_id() -> str:
    return f"prj_{uuid.uuid4().hex}"


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ProjectError("A project needs a name")
    if len(cleaned) > NAME_MAX_LENGTH:
        raise ProjectError(f"Project names are limited to {NAME_MAX_LENGTH} characters")
    return cleaned


def _clean_description(description: Optional[str]) -> str:
    cleaned = (description or "").strip()
    if len(cleaned) > DESCRIPTION_MAX_LENGTH:
        raise ProjectError(f"Project descriptions are limited to {DESCRIPTION_MAX_LENGTH} characters")
    return cleaned


@dataclass
class ProjectMemorySpaces:
    """The caller's view of a project's memory: the shared space, and theirs if it exists."""

    project: Project
    role: ProjectRole
    shared_space_id: Optional[str]
    personal_space_id: Optional[str]


@dataclass
class AddMembersResult:
    """Outcome of a bulk invite, one bucket per reason, in request order."""

    added: List[ProjectMember] = field(default_factory=list)
    already_members: List[str] = field(default_factory=list)
    invalid: List[str] = field(default_factory=list)
    over_capacity: List[str] = field(default_factory=list)


class ProjectService:
    def __init__(
        self,
        repository: Optional[ProjectRepository] = None,
        harness: Optional[HarnessGateway] = None,
        audit: Optional[AuditService] = None,
        notifications: Optional[NotificationService] = None,
        memory: Optional[ProjectMemoryGateway] = None,
        directory: Optional[DirectoryAdapter] = None,
    ):
        self.repository = repository or ProjectRepository()
        self._directory = directory
        self.harness = harness or AssistantsHarnessGateway()
        self.memory = memory or MemorySpacesGateway()
        self.audit = audit or get_audit_service()
        self.notifications = notifications or NotificationService(table_name=self.repository.table_name)
        self.schedules = ProjectSchedules(self.repository, self.notifications)

    # ── people ──────────────────────────────────────────────────────────

    def known_people(self, emails: List[str]) -> dict[str, DirectoryPerson]:
        """The people among ``emails`` who have signed in, by email. Best-effort: ``{}`` on failure.

        A member counts as signed in if their row is bound to an account (they
        have opened the project) *or* the directory knows their email, because
        :meth:`transfer_ownership` can bind them from the directory.
        """
        try:
            return (self._directory or get_directory()).find_by_emails(emails)
        except Exception:
            logger.warning("Directory lookup failed", exc_info=True)
            return {}

    # ── trail ───────────────────────────────────────────────────────────

    def record(self, action: str, actor: User, project_id: str, **details) -> None:
        """One ``project.*`` audit record. Never raises (``AuditService.record``)."""
        self.audit.record(action=action, actor=actor, target_type=TARGET_PROJECT, target_id=project_id, **details)

    def _notify(self, kind: NotificationKind, recipient: str, actor: User, project: Project, **payload) -> None:
        self.notifications.notify(
            recipient_email=recipient,
            kind=kind,
            actor=actor,
            project_id=project.project_id,
            project_name=project.name,
            payload=payload,
        )

    def _notify_members(self, kind: NotificationKind, actor: User, project: Project) -> None:
        """Tell every member (pending invitees too) except the actor. Archive and restore
        are rare, so they reach everyone with no preference to opt out of (G20)."""
        try:
            members = self.repository.list_members(project.project_id)
        except Exception:
            logger.warning("Could not list members of %s to send %s", project.project_id, kind, exc_info=True)
            return
        self.notifications.notify_many(
            (m.email for m in members),
            kind=kind,
            actor=actor,
            project_id=project.project_id,
            project_name=project.name,
        )

    def list_audit(
        self, project_id: str, user: User, *, limit: int, after: Optional[str] = None
    ) -> Tuple[List[AuditRecord], Optional[str]]:
        """The project's audit trail, newest first, for its editors.

        ``after`` is the sort key the previous page ended on. The partition is
        rebuilt from ``project_id``, so a cursor can never page into another target.
        """
        self._require(project_id, user, "editor")
        return self.audit_trail(project_id, limit=limit, after=after)

    def audit_trail(
        self, project_id: str, *, limit: int, after: Optional[str] = None
    ) -> Tuple[List[AuditRecord], Optional[str]]:
        """A project's trail with no permission check: for callers that have made their own."""
        if not self.audit.configured:
            return [], None
        start = {"PK": f"AUDIT#{TARGET_PROJECT}#{project_id}", "SK": after} if after else None
        records, last = self.audit.repository.list_for_target(TARGET_PROJECT, project_id, limit=limit, cursor=start)
        return records, (last or {}).get("SK")

    # ── permission ──────────────────────────────────────────────────────

    def resolve_permission(self, project_id: str, user: User) -> Tuple[Optional[Project], Optional[ProjectRole]]:
        return resolve_project_role(project_id, user.user_id, user.email, repository=self.repository)

    def _require(
        self, project_id: str, user: User, min_role: ProjectRole, *, writable: bool = False
    ) -> Tuple[Project, ProjectRole]:
        project, role = self.resolve_permission(project_id, user)
        if project is None or role is None:
            raise ProjectNotFoundError("Project not found")
        if ROLE_RANK[role] < ROLE_RANK[min_role]:
            raise ProjectPermissionError(f"This requires the {min_role} role on the project")
        if writable and project.status == "archived":
            raise ProjectConflictError("This project is archived. Restore it to make changes.")
        return project, role

    def authorize(
        self, project_id: str, user: User, min_role: ProjectRole, *, writable: bool = False
    ) -> Tuple[Project, ProjectRole]:
        """The role check, for app-api surfaces that act on a part of the project (its harness)."""
        return self._require(project_id, user, min_role, writable=writable)

    def _require_member_manager(self, project_id: str, user: User) -> Tuple[Project, ProjectRole]:
        project, role = self._require(project_id, user, "editor", writable=True)
        if role == "editor" and not project.settings.editors_manage_members:
            raise ProjectPermissionError("Only the project owner can manage members of this project")
        return project, role

    # ── administration (admin.projects) ─────────────────────────────────

    def admin_list_projects(self, *, limit: int, after: Optional[str] = None) -> Tuple[List[Project], Optional[str]]:
        return self.repository.scan_projects(limit, after)

    def admin_get_project(self, project_id: str) -> Project:
        project = self.repository.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError("Project not found")
        return project

    def admin_set_status(self, project_id: str, admin: User, status: ProjectStatus, reason: Optional[str] = None) -> Project:
        """Archive or restore any project, whoever owns it. Recorded with the admin as actor."""
        project = self.admin_get_project(project_id)
        if project.status == status:
            return project
        try:
            saved = self.repository.put_project(
                project.model_copy(update={"status": status, "updated_at": utc_now_iso()}),
                expected_version=project.version,
            )
        except ProjectWriteConflict as e:
            raise ProjectConflictError("The project changed at the same time. Reload and try again.") from e
        self._record_update(admin, project, saved, reason=reason or "admin")
        self._status_changed_schedules(admin, project, saved)
        return saved

    # ── projects ────────────────────────────────────────────────────────

    def get_project(self, project_id: str, user: User) -> Tuple[Project, ProjectRole]:
        return self._require(project_id, user, "viewer")

    def list_projects(self, user: User, include_archived: bool = False) -> List[Tuple[Project, ProjectRole]]:
        """Owned ∪ shared-in, most recently updated first."""
        results: dict[str, Tuple[Project, ProjectRole]] = {
            p.project_id: (p, "owner") for p in self.repository.list_owned(user.user_id)
        }
        memberships = {
            m.project_id: m for m in self.repository.list_memberships(user.email or "") if m.project_id not in results
        }
        for project_id, project in self.repository.batch_get_projects(memberships).items():
            # Ownership may have moved to this user since the member row was read.
            role: ProjectRole = "owner" if project.owner_id == user.user_id else memberships[project_id].role
            results[project_id] = (project, role)

        listed = [r for r in results.values() if include_archived or r[0].status == "active"]
        return sorted(listed, key=lambda r: r[0].updated_at, reverse=True)

    async def create_project(self, user: User, name: str, description: Optional[str] = None) -> Project:
        """META + hidden harness Agent + shared memory space, or none of them.

        The harness and space are created first so META can point at them. If
        anything then fails, both are deleted; a harness or space whose project
        never existed resolves no role for anyone, so even a failed rollback
        leaves nothing reachable. Without Memory Spaces the project starts with
        no space, and :meth:`get_memory_spaces` creates it once they exist.
        """
        clean_name = _clean_name(name)
        clean_description = _clean_description(description)
        project_id = _new_project_id()

        harness_agent_id = await self.harness.create(
            project_id=project_id,
            owner_id=user.user_id,
            owner_name=user.name or user.email,
            name=clean_name,
            description=clean_description,
        )

        shared_space_id: Optional[str] = None
        try:
            if self.memory.enabled:
                shared_space_id = self.memory.create_space(
                    project_id=project_id,
                    scope="shared",
                    owner_id=user.user_id,
                    owner_email=normalize_email(user.email),
                    name=clean_name,
                )
            now = utc_now_iso()
            project = Project(
                project_id=project_id,
                name=clean_name,
                description=clean_description,
                owner_id=user.user_id,
                owner_email=normalize_email(user.email),
                harness_agent_id=harness_agent_id,
                shared_space_id=shared_space_id,
                settings=ProjectSettings(editors_manage_members=editors_manage_members_default()),
                created_at=now,
                updated_at=now,
            )
            self.repository.create_project(project)
        except Exception:
            logger.error("Project %s create failed; rolling back harness %s", project_id, harness_agent_id)
            try:
                await self.harness.delete(harness_agent_id)
            except Exception:
                logger.error("Rollback of harness %s failed; it is unreachable (no project)", harness_agent_id, exc_info=True)
            if shared_space_id:
                self._purge_space_quietly(project_id, shared_space_id)
            raise
        logger.info("Created project %s with harness %s, shared space %s", project_id, harness_agent_id, shared_space_id)
        self.record(AuditAction.PROJECT_CREATED, user, project_id, after={"name": clean_name})
        return project

    async def update_project(
        self,
        project_id: str,
        user: User,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        editors_manage_members: Optional[bool] = None,
        voice_enabled: Optional[bool] = None,
        status: Optional[ProjectStatus] = None,
    ) -> Tuple[Project, ProjectRole]:
        """Editors change name and description; settings (members, voice) and status are the owner's.

        An archived project accepts exactly one change: the owner restoring it.

        A new name or description is carried onto the harness too, after META is
        saved (see :meth:`_sync_harness_identity`).
        """
        project, role = self._require(project_id, user, "editor")

        settings_change = editors_manage_members is not None or voice_enabled is not None
        owner_only = settings_change or status is not None
        if owner_only and role != "owner":
            raise ProjectPermissionError("Only the project owner can change settings or archive the project")

        restoring = project.status == "archived" and status == "active"
        if project.status == "archived" and not restoring:
            raise ProjectConflictError("This project is archived. Restore it to make changes.")
        if restoring and (name is not None or description is not None or settings_change):
            raise ProjectError("Restore the project first, then edit it")

        updates: dict = {}
        if name is not None:
            updates["name"] = _clean_name(name)
        if description is not None:
            updates["description"] = _clean_description(description)
        settings_updates: dict = {}
        if editors_manage_members is not None:
            settings_updates["editors_manage_members"] = editors_manage_members
        if voice_enabled is not None:
            settings_updates["voice_enabled"] = voice_enabled
        if settings_updates:
            updates["settings"] = project.settings.model_copy(update=settings_updates)
        if status is not None:
            updates["status"] = status
        if not updates:
            return project, role

        updates["updated_at"] = utc_now_iso()
        try:
            saved = self.repository.put_project(project.model_copy(update=updates), expected_version=project.version)
        except ProjectWriteConflict as e:
            raise ProjectConflictError("The project changed while you were editing it. Reload and try again.") from e
        self._record_update(user, project, saved)
        if project.status != saved.status:
            self._notify_members("project_archived" if saved.status == "archived" else "project_restored", user, saved)
            await asyncio.to_thread(self._status_changed_schedules, user, project, saved)
        await self._sync_harness_identity(project, saved)
        return saved, role

    def _status_changed_schedules(self, actor: User, before: Project, after: Project) -> None:
        """Archiving freezes the project's schedules; restoring thaws what archiving froze.

        No schedule notice on archive: every member has just been told the project
        is archived, and that is the reason.
        """
        if before.status == after.status:
            return
        if after.status == "archived":
            self.schedules.pause_where(after, REASON_PROJECT_ARCHIVED, actor=actor, notify=False)
        else:
            self.schedules.resume_archived(after)

    async def _sync_harness_identity(self, before: Project, after: Project) -> None:
        """Give the harness the project's new name/description, if either changed.

        After the META write, which is the source of truth and is already saved, so
        a failure here is logged rather than raised: failing the request would tell
        the user a rename that happened did not. The next rename repairs it.
        """
        if (before.name, before.description) == (after.name, after.description):
            return
        try:
            await self.harness.rename(after.harness_agent_id, name=after.name, description=after.description)
        except Exception:
            logger.error(
                "Project %s renamed, but its harness %s kept the old name",
                after.project_id, after.harness_agent_id, exc_info=True,
            )
        # The shared space's name is what the agent sees on its memory block.
        if after.shared_space_id and before.name != after.name and self.memory.enabled:
            try:
                self.memory.rename_space(after.shared_space_id, after.name)
            except Exception:
                logger.error(
                    "Project %s renamed, but its shared space %s kept the old name",
                    after.project_id, after.shared_space_id, exc_info=True,
                )

    def _record_update(self, actor: User, before: Project, after: Project, reason: Optional[str] = None) -> None:
        if before.status != after.status:
            action = AuditAction.PROJECT_ARCHIVED if after.status == "archived" else AuditAction.PROJECT_RESTORED
            self.record(action, actor, after.project_id, reason=reason)
        fields = {
            "name": (before.name, after.name),
            "description": (before.description, after.description),
            "editorsManageMembers": (
                before.settings.editors_manage_members, after.settings.editors_manage_members
            ),
            "voiceEnabled": (before.settings.voice_enabled, after.settings.voice_enabled),
        }
        changed = sorted(k for k, (old, new) in fields.items() if old != new)
        if changed:
            self.record(
                AuditAction.PROJECT_UPDATED, actor, after.project_id, changes=changed,
                before={k: fields[k][0] for k in changed}, after={k: fields[k][1] for k in changed},
            )

    async def purge_project(self, project_id: str, user: User) -> None:
        """Hard delete. Owner only, archived only.

        Harness first, rows last: if anything fails part-way the project row is
        still there, so the owner can retry, and the harness delete tolerates an
        already-deleted id.
        """
        project, _ = self._require(project_id, user, "owner")
        if project.status != "archived":
            raise ProjectConflictError("Archive the project before deleting it")
        await self.harness.delete(project.harness_agent_id)
        # Spaces before rows: the rows are the only record of which spaces the
        # project owns, so a failure here must leave them for the retry.
        for space_id in self._owned_space_ids(project):
            self.memory.purge_space(space_id)
        # Schedules live in their creators' partitions, found only through the
        # pointers the row delete below removes, so they go first.
        await asyncio.to_thread(self.schedules.delete_all, project_id)
        deleted = self.repository.delete_project_rows(project_id)
        logger.info("Purged project %s (%d rows, harness %s)", project_id, deleted, project.harness_agent_id)
        self.record(AuditAction.PROJECT_DELETED, user, project_id, before={"name": project.name})

    # ── memory (Phase 2.4) ──────────────────────────────────────────────

    def _owned_space_ids(self, project: Project) -> List[str]:
        ids = self.repository.list_personal_space_ids(project.project_id)
        return ([project.shared_space_id] if project.shared_space_id else []) + ids

    def _purge_space_quietly(self, project_id: str, space_id: str) -> None:
        try:
            self.memory.purge_space(space_id)
        except Exception:
            logger.error(
                "Could not delete space %s of project %s; it is unreachable (no project pointer)",
                space_id, project_id, exc_info=True,
            )

    def get_memory_spaces(self, project_id: str, user: User) -> ProjectMemorySpaces:
        """The project's shared space and the caller's own, for any member.

        Creates the shared space if the project has none yet: projects made
        before 2.4, or while Memory Spaces were off. Two callers racing here
        both create one; only the first pointer write wins and the loser
        deletes its space. The caller's personal space is only looked up,
        never created (:meth:`get_or_create_personal_space`).
        """
        project, role = self._require(project_id, user, "viewer")
        shared = project.shared_space_id
        if shared is None and self.memory.enabled and project.status == "active":
            shared = self._attach_shared_space(project)
        personal = self.repository.get_personal_space_id(project_id, user.user_id) if user.user_id else None
        return ProjectMemorySpaces(project=project, role=role, shared_space_id=shared, personal_space_id=personal)

    def _attach_shared_space(self, project: Project) -> Optional[str]:
        space_id = self.memory.create_space(
            project_id=project.project_id,
            scope="shared",
            owner_id=project.owner_id,
            owner_email=project.owner_email,
            name=project.name,
        )
        if self.repository.set_shared_space_id(project.project_id, space_id):
            logger.info("Attached shared space %s to project %s", space_id, project.project_id)
            return space_id
        self._purge_space_quietly(project.project_id, space_id)
        current = self.repository.get_project(project.project_id)
        return current.shared_space_id if current else None

    def get_or_create_personal_space(self, project_id: str, user: User) -> str:
        """The caller's ``personal_in_project`` space, created on first use.

        Any member may keep their own memory in a project, viewers included;
        creating one needs an active project. Racing callers converge on one
        space through the pointer row's conditional write.
        """
        project, _ = self._require(project_id, user, "viewer", writable=True)
        if not user.user_id:
            raise ProjectError("Your account has no user id yet; sign in again")
        existing = self.repository.get_personal_space_id(project_id, user.user_id)
        if existing:
            return existing
        if not self.memory.enabled:
            raise ProjectError("Memory is not enabled in this environment")
        space_id = self.memory.create_space(
            project_id=project_id,
            scope="personal_in_project",
            owner_id=user.user_id,
            owner_email=normalize_email(user.email),
            name=project.name,
            user_id=user.user_id,
        )
        winner = self.repository.claim_personal_space(project_id, user.user_id, space_id, utc_now_iso())
        if winner != space_id:
            self._purge_space_quietly(project_id, space_id)
        return winner

    # ── tasks ───────────────────────────────────────────────────────────

    def list_shared_tasks(self, project_id: str, user: User) -> List[SharedTask]:
        """Tasks members have shared to the project, most recently shared first.

        Unpaginated: there is at most one pointer per shared task, so the list is
        bounded by how much the project has shared, not by its history.
        """
        self._require(project_id, user, "viewer")
        return sorted(self.repository.list_shared_tasks(project_id), key=lambda t: t.shared_at, reverse=True)

    # ── members ─────────────────────────────────────────────────────────

    def list_members(self, project_id: str, user: User) -> Tuple[Project, ProjectRole, List[ProjectMember]]:
        project, role = self._require(project_id, user, "viewer")
        members = sorted(self.repository.list_members(project_id), key=lambda m: m.email)
        return project, role, members

    def add_members(self, project_id: str, user: User, emails: List[str], role: MemberRole) -> AddMembersResult:
        project, _ = self._require_member_manager(project_id, user)
        if len(emails) > MAX_EMAILS_PER_REQUEST:
            raise ProjectError(f"Add at most {MAX_EMAILS_PER_REQUEST} people at a time")

        result = AddMembersResult()
        cap = max_members()
        for raw in dict.fromkeys(normalize_email(e) for e in emails if e and e.strip()):
            if not is_valid_email(raw):
                result.invalid.append(raw)
                continue
            if raw == project.owner_email:
                result.already_members.append(raw)
                continue
            if result.over_capacity:
                result.over_capacity.append(raw)
                continue
            now = utc_now_iso()
            member = ProjectMember(
                project_id=project_id,
                email=raw,
                role=role,
                invited_by=user.user_id,
                created_at=now,
                updated_at=now,
            )
            try:
                self.repository.add_member(member, max_members=cap, now=now)
                result.added.append(member)
                self.record(AuditAction.PROJECT_MEMBER_ADDED, user, project_id, after={"email": raw, "role": role})
                self._notify("project_invited", raw, user, project, role=role)
            except ProjectWriteConflict as e:
                if 0 in e.failed:
                    result.already_members.append(raw)
                    continue
                current = self.repository.get_project(project_id)
                if current is None:
                    raise ProjectNotFoundError("Project not found") from e
                if current.status != "active":
                    raise ProjectConflictError("This project is archived. Restore it to make changes.") from e
                result.over_capacity.append(raw)
        return result

    def update_member_role(self, project_id: str, user: User, email: str, role: MemberRole) -> ProjectMember:
        project, _ = self._require_member_manager(project_id, user)
        target = normalize_email(email)
        if target == project.owner_email:
            raise ProjectError("The owner's role can't be changed. Transfer ownership instead.")
        current = self.repository.get_member(project_id, target)
        updated = self.repository.update_member_role(project_id, target, role, utc_now_iso())
        if updated is None:
            raise ProjectNotFoundError("That person is not a member of this project")
        if current is not None and current.role != role:
            self.record(
                AuditAction.PROJECT_MEMBER_ROLE_CHANGED, user, project_id, changes=["role"],
                before={"email": target, "role": current.role}, after={"email": target, "role": role},
            )
            self._notify("project_role_changed", target, user, project, role=role)
            if role == "viewer":
                self.schedules.pause_where(project, REASON_NOT_EDITOR, owner_email=target, actor=user)
        return updated

    def remove_member(self, project_id: str, user: User, email: str) -> None:
        """Remove someone else. To remove yourself, :meth:`leave`."""
        target = normalize_email(email)
        if target == normalize_email(user.email or ""):
            self.leave(project_id, user)
            return
        project, _ = self._require_member_manager(project_id, user)
        if target == project.owner_email:
            raise ProjectError("The owner can't be removed. Transfer ownership first.")
        member = self.repository.get_member(project_id, target)
        self._delete_member(project_id, target)
        self.record(
            AuditAction.PROJECT_MEMBER_REMOVED, user, project_id,
            before={"email": target, "role": member.role if member else None},
        )
        self._notify("project_removed", target, user, project)
        self.schedules.pause_where(project, REASON_MEMBER_REMOVED, owner_email=target, actor=user)

    def leave(self, project_id: str, user: User) -> None:
        project, role = self._require(project_id, user, "viewer")
        if role == "owner":
            raise ProjectConflictError("The owner can't leave. Transfer ownership or delete the project.")
        email = normalize_email(user.email)
        self._delete_member(project_id, email)
        self.record(
            AuditAction.PROJECT_MEMBER_REMOVED, user, project_id, before={"email": email, "role": role}, reason="left"
        )
        self._notify("project_member_left", project.owner_email, user, project, role=role)
        self.schedules.pause_where(project, REASON_MEMBER_REMOVED, owner_email=email, actor=user)

    def _delete_member(self, project_id: str, email: str) -> None:
        try:
            self.repository.remove_member(project_id, email, utc_now_iso())
        except ProjectWriteConflict as e:
            raise ProjectNotFoundError("That person is not a member of this project") from e

    def _bind_member(self, project_id: str, member: ProjectMember) -> ProjectMember:
        """Bind an unbound member to the account their email signs in as, if the directory knows it.

        A member is otherwise bound the first time they open the project
        (:func:`resolve_project_role`); this covers someone who has signed in but
        not opened it yet. When the users table holds more than one account for an
        email, the directory answers with the one that signed in most recently.
        """
        person = self.known_people([member.email]).get(member.email)
        if person is None or not person.user_id:
            return member
        self.repository.set_member_user_id(project_id, member.email, person.user_id)
        return member.model_copy(update={"user_id": person.user_id})

    def transfer_ownership(self, project_id: str, user: User, new_owner_email: str) -> Project:
        """Hand the project to an existing editor; the old owner becomes an editor."""
        project, _ = self._require(project_id, user, "owner", writable=True)
        target = normalize_email(new_owner_email)
        member = self.repository.get_member(project_id, target)
        if member is None:
            raise ProjectNotFoundError("That person is not a member of this project")
        if member.role != "editor":
            raise ProjectConflictError("Ownership can only go to an editor. Make them an editor first.")
        if not member.user_id:
            member = self._bind_member(project_id, member)
        if not member.user_id:
            raise ProjectConflictError(
                "They haven't signed in yet. Ownership can be transferred once they have."
            )
        try:
            self.repository.transfer_ownership(project, member, utc_now_iso())
        except ProjectWriteConflict as e:
            raise ProjectConflictError("The project changed during the transfer. Reload and try again.") from e
        logger.info("Project %s ownership transferred to %s", project_id, member.user_id)
        self.record(
            AuditAction.PROJECT_TRANSFERRED, user, project_id, changes=["ownerEmail"],
            before={"ownerEmail": project.owner_email}, after={"ownerEmail": member.email},
        )
        self._notify("project_ownership_transferred", member.email, user, project)
        transferred = self.repository.get_project(project_id)
        if transferred is None:
            raise ProjectNotFoundError("Project not found")
        return transferred
