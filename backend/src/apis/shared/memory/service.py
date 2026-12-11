"""Service layer for Memory Spaces (PR-1, data layer).

Owns space lifecycle, permission resolution, sharing, and entry/index I/O —
composing the DynamoDB repository (``repository.py``) with the S3 byte store
(``store.py``). This is the data-layer API that the runtime read/write path
(PR-2/PR-4) and the app-api user surface (PR-5) call; PR-1 adds no routes,
tools, or system-prompt wiring.

**Access control is identity-based and enforced here**, at the one chokepoint
``resolve_permission`` — mirroring ``resolve_assistant_permission``. The owner
is stored on the space; shared grants are ``viewer``/``editor`` member rows.
Every read requires ``viewer+``; every write requires ``editor+``; sharing and
deletion require ``owner``. There is no content inspection — governance is the
grant, consistent with how the platform treats every other shared entity.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Collection, Dict, List, Literal, Optional, Sequence, Set, Tuple, TypeVar

from .format import (
    Frontmatter,
    MemoryFormatError,
    extract_links,
    frontmatter_from_parsed,
    Item,
    new_anchor,
    parse_file,
    render_file,
    render_items,
    strip_anchors,
    validate_slug,
)
from .models import (
    ArchivedItem,
    EntryType,
    FileFormat,
    FileVersion,
    FileVersionReason,
    ItemProvenance,
    MaintenanceOp,
    MaintenanceVerification,
    MemoryEntryRef,
    MemoryIndex,
    MemoryProposal,
    MemoryScope,
    MemorySpace,
    ProposalState,
    ProposerKind,
    Role,
    ShareRole,
    SpaceMember,
)
from .lint import (
    LintFinding,
    block_message,
    lint_description,
    lint_for_read,
    lint_index,
    lint_items,
    lint_mode_for,
    lint_settings,
    warning_messages,
)
from .maintenance.ops import CompactionResult, NewFile, apply_ops
from .repository import ManifestTooLargeError, MemorySpaceRepository, OptimisticLockError
from .store import (
    MemorySpaceStore,
    MemorySpaceStoreError,
    compute_content_hash,
    content_key,
    get_memory_space_store,
)
from .templates import DEFAULT_TEMPLATE_ID, get_template, is_valid_template
from .tokens import TokenCount, count_file_tokens, estimate_tokens
from .validation import (
    CanonicalSave,
    CurrentFile,
    FileTarget,
    build_name_table,
    check_name_collisions,
    freeform_link_warnings,
    validate_canonical_save,
    validate_index_links,
)

logger = logging.getLogger(__name__)

_ROLE_RANK: Dict[str, int] = {"viewer": 1, "editor": 2, "owner": 3}

# Bounded read-modify-retry attempts when a shared space's manifest is being
# edited concurrently. Entry writes touch a single slug, so re-reading the
# fresh manifest and re-applying the change is safe; only a sustained race
# exhausts this and surfaces as a conflict.
_MAX_MANIFEST_RETRIES = 5

# Default soft cap on the number of entries (≈ index lines). Consolidation
# reports when a space is over it — it never auto-evicts (that's a judgment
# call for the future LLM pass). ≈ 200 entries ≈ 4k always-loaded tokens/turn.
_DEFAULT_INDEX_CAP = 200

# Wikilinks in MEMORY.md: [[slug]] pointers into the entry set.
_WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")

_T = TypeVar("_T")

# Per-file token thresholds (Shared Projects §4.6). A canonical file over the
# hard cap is rejected; crossing the soft threshold is reported. Freeform
# entries only get warnings, so spaces written before 2.3 keep working.
_DEFAULT_FILE_HARD_CAP_TOKENS = 8_000
_DEFAULT_FILE_SOFT_THRESHOLD_PCT = 75

_FILE_FORMATS = ("freeform", "canonical")


def _env_int(name: str, default: int, *, minimum: int) -> int:
    raw = os.environ.get(name)
    if raw:
        try:
            return max(minimum, int(raw))
        except ValueError:
            logger.warning("invalid %s=%r; using default", name, raw)
    return default


def file_hard_cap_tokens() -> int:
    return _env_int("MEMORY_FILE_HARD_CAP_TOKENS", _DEFAULT_FILE_HARD_CAP_TOKENS, minimum=1)


def file_soft_threshold_tokens() -> int:
    pct = min(100, _env_int("MEMORY_FILE_SOFT_THRESHOLD_PCT", _DEFAULT_FILE_SOFT_THRESHOLD_PCT, minimum=1))
    return file_hard_cap_tokens() * pct // 100


def archive_retention_days(scope: str) -> int:
    """How long an archived item stays restorable: a project's shared memory keeps it
    ``MEMORY_ARCHIVE_RETENTION_DAYS`` (365), anything else
    ``MEMORY_PERSONAL_ARCHIVE_RETENTION_DAYS`` (30, an undo window)."""
    if scope == "shared":
        return _env_int("MEMORY_ARCHIVE_RETENTION_DAYS", 365, minimum=1)
    return _env_int("MEMORY_PERSONAL_ARCHIVE_RETENTION_DAYS", 30, minimum=1)


def _normalize_email(email: Optional[str]) -> str:
    return (email or "").strip().lower()


@dataclass
class SaveContext:
    """Where a save came from, for its items' provenance (Shared Projects 2.5a-2).

    ``restored`` maps an anchor coming back from the archive to the provenance
    it left with; everything else describes this save.
    """

    source_session_id: Optional[str] = None
    proposal_id: Optional[str] = None
    proposed_by: Optional[str] = None
    approved_by: Optional[str] = None
    restored: Dict[str, ItemProvenance] = field(default_factory=dict)
    # Maintenance (2.6): why each anchor leaving the file left, and what replaced it.
    archive_reasons: Dict[str, Tuple[str, Optional[str]]] = field(default_factory=dict)
    # A split (2.6c): anchors arriving from another file, with the provenance
    # they carry, and anchors that leave without an archive row (moved to a new
    # file, or a split's pointer that an undo takes back out).
    moved: Dict[str, ItemProvenance] = field(default_factory=dict)
    not_archived: Set[str] = field(default_factory=set)


def max_pending_proposals() -> int:
    """Pending proposals a space may hold (``MEMORY_MAX_PENDING_PROPOSALS``, default 100)."""
    return _env_int("MEMORY_MAX_PENDING_PROPOSALS", 100, minimum=1)


# A reviewer's note on a decision, like a share's hand-off note.
MAX_PROPOSAL_NOTE_CHARS = 280


def _new_proposal_id() -> str:
    """Sorts by creation time, so a space's ``PROPOSAL#`` rows list oldest first."""
    return f"{int(datetime.now(timezone.utc).timestamp() * 1000):013d}-{uuid.uuid4().hex[:8]}"


def _next_version(ref: Optional[MemoryEntryRef]) -> int:
    """The version number a save of ``ref``'s slug commits.

    An entry written before history existed has version 0 and no rows; its
    old content becomes version 1 (``baseline``) and the save version 2.
    """
    if ref is None:
        return 1
    return ref.version + 1 if ref.version else 2


def _index_cap() -> int:
    """Soft entry cap, overridable via ``MEMORY_SPACE_INDEX_CAP``."""
    raw = os.environ.get("MEMORY_SPACE_INDEX_CAP")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            logger.warning("invalid MEMORY_SPACE_INDEX_CAP=%r; using default", raw)
    return _DEFAULT_INDEX_CAP


# ``save_entry``'s ``base_content_hash`` for a save that must create the file.
NEW_FILE = ""

IndexLinkOutcome = Literal["added", "already_linked", "over_budget"]
# How a saved file's own index line went: a new file's ``IndexLinkOutcome``, or
# for an update whose description changed ``refreshed`` (the line now says it),
# ``link_only`` (the line now just links the file: the index is at its budget),
# or ``not_linked`` (no line of its own to refresh).
IndexSyncOutcome = Literal["added", "already_linked", "over_budget", "refreshed", "link_only", "not_linked"]


def _index_line(slug: str, description: str) -> str:
    """One canonical index line: ``- [[slug]] — description``, or just the link."""
    summary = " ".join((description or "").split())
    return f"- [[{slug}]] — {summary}" if summary else f"- [[{slug}]]"


def _own_line_pattern(slug: str) -> "re.Pattern[str]":
    """A list line that starts with ``[[slug]]``: the line ``add_index_link`` writes, or one shaped like it."""
    return re.compile(r"^(\s*)[-*]\s+\[\[\s*" + re.escape(slug) + r"\s*\]\]", re.IGNORECASE)


_TRAILING_ANCHOR = re.compile(r"\s*<!--\s*e:[^>]*-->\s*$")


def _with_own_line(index_text: str, slug: str, line: str) -> str:
    """``index_text`` with each of ``slug``'s own lines replaced by ``line``, keeping indent and anchor."""
    pattern = _own_line_pattern(slug)
    out = []
    for current in index_text.split("\n"):
        match = pattern.match(current)
        if match is None:
            out.append(current)
            continue
        anchor = _TRAILING_ANCHOR.search(current)
        out.append(f"{match.group(1)}{line}{anchor.group(0) if anchor else ''}")
    return "\n".join(out)


def _without_starter(index_text: str, template: str) -> str:
    """The index with an untouched one-heading starter (the blank template's) reduced to that heading.

    A starter with sections (chief of staff, research notebook) is structure
    worth keeping, so it is left as it is.
    """
    if not is_valid_template(template):
        return index_text
    lines = get_template(template).starter_index.strip().splitlines()
    if index_text.strip() != "\n".join(lines) or sum(line.startswith("#") for line in lines) != 1:
        return index_text
    return f"{lines[0]}\n"


def _append_index_line(index_text: str, line: str) -> str:
    """``line`` after the index's text: in its list if it ends with one, else after a blank line."""
    body = index_text.rstrip()
    if not body:
        return f"{line}\n"
    separator = "\n" if body.splitlines()[-1].lstrip().startswith("- ") else "\n\n"
    return f"{body}{separator}{line}\n"


class MemorySpaceError(RuntimeError):
    """Base class for memory-space service errors (translated by the API layer)."""


class MemorySpaceNotFoundError(MemorySpaceError):
    """The space does not exist (or the caller may not even know it does)."""


class MemoryEntryNotFoundError(MemorySpaceNotFoundError):
    """The space is there and readable, but the entry is not.

    A subclass, so every caller that catches :class:`MemorySpaceNotFoundError`
    behaves as before; the project harness's tools tell the two apart.
    """


class MemorySpacePermissionError(MemorySpaceError):
    """The caller lacks the required role on the space."""


class MemorySpaceConcurrencyError(MemorySpaceError):
    """A shared space's manifest kept changing under a bounded retry loop.

    Surfaced to the API layer as ``409 Conflict`` — the write is safe to retry
    from a fresh read.
    """


class MemoryProposalStateError(MemorySpaceError):
    """The proposal was already decided or withdrawn (409), or there are too many pending."""


class MemoryValidationError(MemorySpaceError):
    """A save failed validation (§4.3); nothing was written.

    ``code`` is the stable reason (``prose_in_body``, ``over_hard_cap``, …).
    The message is meant for the person or agent who made the save.
    """

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def from_format_error(cls, exc: MemoryFormatError) -> "MemoryValidationError":
        return cls(str(exc), code=exc.code)


@dataclass
class SaveResult:
    """What a save wrote, plus what the caller should hear about it."""

    ref: MemoryEntryRef
    warnings: List[str] = field(default_factory=list)
    minted_anchors: List[str] = field(default_factory=list)
    removed_anchors: List[str] = field(default_factory=list)
    archived_links: List[str] = field(default_factory=list)
    over_soft_threshold: bool = False
    # Maintenance splits (2.6c): the files this save created, and how each one's
    # index line went (``added``, ``already_linked``, ``over_budget``, or absent).
    created: List[MemoryEntryRef] = field(default_factory=list)
    created_indexed: Dict[str, str] = field(default_factory=dict)
    # Content lint (2.7): what the check found in the text this save added or changed.
    lint: List[LintFinding] = field(default_factory=list)
    # The description the file had before this save (None for a new file), so a
    # caller can tell whether its index line needs to follow it.
    previous_description: Optional[str] = None
    # The file's old name, when this save renamed it (``replaces``).
    renamed_from: Optional[str] = None


@dataclass
class IndexSaveResult:
    """An index save, plus what the caller should hear about it (warnings, content lint)."""

    space: MemorySpace
    warnings: List[str] = field(default_factory=list)
    lint: List[LintFinding] = field(default_factory=list)


@dataclass
class PreparedSave:
    """A save that passed every check (§4.3 steps 1–5) and has not been written yet."""

    slug: str
    text: str
    current_ref: Optional[MemoryEntryRef]
    validated: Optional[CanonicalSave]
    current_items: Tuple[Item, ...]
    warnings: List[str]
    count: TokenCount
    over_soft: bool
    lint: List[LintFinding] = field(default_factory=list)
    # The name ``current_ref`` is saved under now, when the save renames it.
    renamed_from: Optional[str] = None


@dataclass
class MemorySpaceExport:
    """The full readable corpus of a space, gathered for a `.zip` download (§9).

    Loss-free snapshot: the space metadata, the ``MEMORY.md`` index text, and
    every entry paired with its raw bytes (frontmatter intact). ``members`` is
    populated only for editor+ callers — a viewer gets the corpus without the
    grant list, mirroring the ``list_members`` gate.
    """

    space: MemorySpace
    role: Role
    index_text: str
    files: List[Tuple[MemoryEntryRef, bytes]] = field(default_factory=list)
    members: List[SpaceMember] = field(default_factory=list)
    # Item-format spaces (Shared Projects 2.7): each file's ``{anchor: provenance}``.
    provenance: Dict[str, Dict[str, ItemProvenance]] = field(default_factory=dict)


@dataclass
class ConsolidationReport:
    """Result of a deterministic consolidation (health) pass over a space (A6).

    The pass auto-fixes only storage hygiene — orphaned content-addressed
    objects with no manifest/index reference are deleted (``orphans_deleted``).
    Everything that needs a judgment call is *reported*, not mutated:
    ``duplicate_groups`` (entries sharing a content hash — which slug survives
    is semantic), ``dead_links`` (``[[slug]]`` pointers in MEMORY.md with no
    entry), and ``over_cap`` (entry count past the soft index cap — which entry
    to drop is semantic). The LLM consolidation pass (Workstream B) extends this
    seam to act on those reports.
    """

    space_id: str
    entry_count: int
    index_cap: int
    over_cap: bool
    orphans_deleted: int = 0
    duplicate_groups: List[List[str]] = field(default_factory=list)
    dead_links: List[str] = field(default_factory=list)
    stripped_dead_links: bool = False


def _clean_note(note: Optional[str]) -> Optional[str]:
    text = " ".join((note or "").split())
    if len(text) > MAX_PROPOSAL_NOTE_CHARS:
        raise MemoryValidationError(
            f"A note can be at most {MAX_PROPOSAL_NOTE_CHARS} characters.", code="note_too_long"
        )
    return text or None


def _taken(slug: str) -> str:
    return f"'{slug}' is already the name of another file."


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_space_id() -> str:
    return f"spc_{uuid.uuid4().hex}"


def _get_nested(data: Dict[str, Any], dotted: str) -> Any:
    """Resolve a dotted key (``commitments.due``) against a nested dict."""
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


@dataclass(frozen=True)
class _PendingFile:
    """A file a pending split would create, so the pointer to it resolves while the proposal is checked."""

    slug: str
    aliases: Tuple[str, ...] = ()
    archived: bool = False


def _check_pins_kept(current_ref: Optional[MemoryEntryRef], validated: CanonicalSave) -> None:
    pinned = set(current_ref.pinned) if current_ref is not None else set()
    dropped = sorted(pinned & set(validated.removed_anchors))
    if dropped:
        raise MemoryValidationError(
            f"{'An item' if len(dropped) == 1 else f'{len(dropped)} items'} this save leaves out "
            f"{'is' if len(dropped) == 1 else 'are'} pinned ({', '.join(dropped)}). "
            "Keep pinned items in the file. Only a person can unpin one (an editor, for "
            "project memory), so ask them to if it should go.",
            code="pinned_item_removed",
        )



def _copy_names_space(space: MemorySpace) -> bool:
    """Whether the personal assistant copy that made ``space`` still names it.

    One consistent read of the copy. Fails closed: a read that errors counts as
    named, so the space stays undeletable rather than being removed under a live
    assistant.
    """
    from apis.shared.personal_assistants.copies import copy_names_space

    try:
        return copy_names_space(str(space.assistant_id), space.space_id)
    except Exception:  # noqa: BLE001 — unknown is "named"
        logger.warning("memory-spaces: couldn't read the copy for space=%s", space.space_id, exc_info=True)
        return True

class MemorySpaceService:
    """Lifecycle + permission + I/O for Memory Spaces."""

    def __init__(
        self,
        repository: Optional[MemorySpaceRepository] = None,
        store: Optional[MemorySpaceStore] = None,
        token_counter: Optional[Callable[[str], TokenCount]] = None,
    ) -> None:
        self.repository = repository or MemorySpaceRepository()
        self.store = store or get_memory_space_store()
        self._count_tokens = token_counter or count_file_tokens

    # ---- permission ----------------------------------------------------

    def resolve_permission(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> Tuple[Optional[MemorySpace], Optional[Role]]:
        """Resolve the caller's role on a space.

        Returns ``(space, role)`` where role is ``owner``/``editor``/``viewer``,
        or ``(space, None)`` if the caller has no grant, or ``(None, None)`` if
        the space does not exist. Mirrors ``resolve_assistant_permission``.

        A project's spaces take their role from the project instead
        (:meth:`_resolve_project_role`), and resolve as missing for anyone
        outside it.
        """
        space = self.repository.get_space(space_id)
        if space is None:
            return None, None
        if space.is_project_space:
            role = self._resolve_project_role(space, user_id, user_email)
            return (space, role) if role is not None else (None, None)
        if space.owner_id == user_id:
            return space, "owner"
        if user_email:
            member = self.repository.get_member(space_id, user_email)
            if member is not None:
                return space, member.permission
        return space, None

    @staticmethod
    def _resolve_project_role(
        space: MemorySpace, user_id: str, user_email: Optional[str]
    ) -> Optional[Role]:
        """A project space's role, from the project's membership (§3.3).

        No ``MEMBER#`` rows are written for these spaces, so membership has one
        source of truth. Nobody resolves ``owner``: deleting and sharing belong
        to the project, not to the space. The shared space gives editors (the
        project owner included) ``editor`` and viewers ``viewer``; a
        ``personal_in_project`` space gives its member ``editor`` while they
        belong to the project, and nobody else anything. An archived project's
        spaces are read-only, and while Shared Projects is off they resolve
        for no one.
        """
        from apis.shared.feature_flags import projects_enabled
        from apis.shared.projects.access import resolve_project_role

        if not projects_enabled() or not space.project_id:
            return None
        if space.scope == "personal_in_project" and space.user_id != user_id:
            return None
        project, project_role = resolve_project_role(space.project_id, user_id, user_email)
        if project is None or project_role is None:
            return None
        if project.status == "archived":
            return "viewer"
        if space.scope == "personal_in_project":
            return "editor"
        return "viewer" if project_role == "viewer" else "editor"

    def _require_own_space(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        min_role: Role,
        *,
        allow_orphaned_assistant: bool = False,
    ) -> Tuple[MemorySpace, Role]:
        """:meth:`_require` for actions a project space never allows directly.

        Sharing, leaving and deleting a project's space go through the project
        (its members and its purge), so a member who can see the space is told
        where to go instead of getting a bare 403. An assistant's space is the
        same, except that its owner may delete it once no copy names it
        (``allow_orphaned_assistant``): a setup or delete that failed halfway
        must not leave a space nobody can remove.
        """
        space, _ = self.resolve_permission(space_id, user_id, user_email)
        if space is not None and space.is_project_space:
            raise MemorySpaceError(
                "This memory belongs to a project. Its access follows the project's "
                "members, and it is deleted with the project."
            )
        if space is not None and space.is_assistant_space and not (
            allow_orphaned_assistant and space.owner_id == user_id and not _copy_names_space(space)
        ):
            # Only its owner reads it, and their assistant writes it (§6.1); a share
            # would let someone else write what every turn and headless run reads.
            raise MemorySpaceError(
                "This memory belongs to your personal assistant. It can't be shared, "
                "and it is deleted with the assistant."
            )
        return self._require(space_id, user_id, user_email, min_role)

    def _require(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        min_role: Role,
    ) -> Tuple[MemorySpace, Role]:
        space, role = self.resolve_permission(space_id, user_id, user_email)
        if space is None:
            raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
        if role is None or _ROLE_RANK[role] < _ROLE_RANK[min_role]:
            raise MemorySpacePermissionError(
                f"'{min_role}' access required on memory space '{space_id}'"
            )
        return space, role

    # ---- lifecycle -----------------------------------------------------

    def create_space(
        self,
        owner_id: str,
        owner_email: str,
        name: str,
        template: str = DEFAULT_TEMPLATE_ID,
        file_format: FileFormat = "freeform",
    ) -> MemorySpace:
        """Create a space seeded from a template; returns the persisted space.

        ``file_format="canonical"`` makes every entry an item list checked on
        save (Shared Projects §4.2). It is fixed for the life of the space.
        """
        if not owner_id:
            raise MemorySpaceError("owner_id is required to create a space")
        if not name or not name.strip():
            raise MemorySpaceError("a memory space name is required")
        if not is_valid_template(template):
            raise MemorySpaceError(f"unknown template '{template}'")
        if file_format not in _FILE_FORMATS:
            raise MemorySpaceError(f"unknown file format '{file_format}'")
        return self._create(owner_id, owner_email, name, template, file_format)

    def create_project_space(
        self,
        *,
        project_id: str,
        scope: MemoryScope,
        owner_id: str,
        owner_email: str,
        name: str,
        user_id: Optional[str] = None,
    ) -> MemorySpace:
        """Create one of a project's spaces. No permission check: the project decides.

        Called by ``apis.shared.projects`` only, never from a user-facing route.
        Project spaces are always ``canonical`` (Shared Projects §4.2). The
        owner fields record who created the space; nothing reads them for
        access. ``user_id`` is required for ``personal_in_project``.
        """
        if scope not in ("shared", "personal_in_project"):
            raise MemorySpaceError(f"'{scope}' is not a project scope")
        if not project_id:
            raise MemorySpaceError("project_id is required for a project space")
        if scope == "personal_in_project" and not user_id:
            raise MemorySpaceError("user_id is required for a personal project space")
        if not name or not name.strip():
            raise MemorySpaceError("a memory space name is required")
        return self._create(
            owner_id,
            owner_email,
            name,
            DEFAULT_TEMPLATE_ID,
            "canonical",
            scope=scope,
            project_id=project_id,
            user_id=user_id if scope == "personal_in_project" else None,
        )

    def create_assistant_space(
        self,
        *,
        assistant_id: str,
        owner_id: str,
        owner_email: str,
        name: str,
        template: str,
    ) -> MemorySpace:
        """Create a personal assistant's space (personal-assistants §6.1). No permission check.

        Called by ``/assistant`` setup only, for the caller's own copy. The space is
        the owner's ``personal`` space, ``canonical`` like a project's (its tools are
        the project harness's ``mine`` tools), and marked with the copy, so its saves
        are linted and it can't be shared or deleted on its own. An unknown template
        (a blueprint published before a template was removed) starts blank.
        """
        if not assistant_id or not owner_id:
            raise MemorySpaceError("assistant_id and owner_id are required for an assistant's space")
        if not name or not name.strip():
            raise MemorySpaceError("a memory space name is required")
        return self._create(
            owner_id,
            owner_email,
            name,
            template if is_valid_template(template) else DEFAULT_TEMPLATE_ID,
            "canonical",
            assistant_id=assistant_id,
        )

    def _create(
        self,
        owner_id: str,
        owner_email: str,
        name: str,
        template: str,
        file_format: FileFormat,
        *,
        scope: MemoryScope = "personal",
        project_id: Optional[str] = None,
        user_id: Optional[str] = None,
        assistant_id: Optional[str] = None,
    ) -> MemorySpace:
        tmpl = get_template(template)
        space_id = _new_space_id()
        now = _now_iso()

        # Seed the human-readable MEMORY.md index in S3.
        index_bytes = tmpl.starter_index.encode("utf-8")
        index_key = self.store.put(
            space_id=space_id, content=index_bytes, content_type="text/markdown"
        )

        space = MemorySpace(
            space_id=space_id,
            name=name.strip(),
            template=template,
            owner_id=owner_id,
            owner_email=(owner_email or "").strip().lower(),
            created_at=now,
            updated_at=now,
            index_s3_key=index_key,
            index_content_hash=compute_content_hash(index_bytes),
            file_format=file_format,
            scope=scope,
            project_id=project_id,
            user_id=user_id,
            assistant_id=assistant_id,
        )
        self.repository.put_space(space)
        try:
            self.repository.put_index(MemoryIndex(space_id=space_id, entries=[], version=0))
        except Exception:
            # A space row with no index is one nobody asked for. An assistant's
            # can't be deleted from the Memory page while its copy names it, so
            # never leave one behind.
            try:
                self._purge(space_id)
            except Exception:  # noqa: BLE001 — the create's own error is the one to raise
                logger.warning("memory-spaces: couldn't remove half-created space=%s", space_id, exc_info=True)
            raise
        logger.info(
            "memory-spaces: created space=%s owner=%s template=%s scope=%s project=%s",
            space_id,
            owner_id,
            template,
            scope,
            project_id,
        )
        return space

    def get_space(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> MemorySpace:
        space, _ = self._require(space_id, user_id, user_email, "viewer")
        return space

    def list_spaces_for_user(
        self, user_id: str, user_email: Optional[str] = None
    ) -> List[Tuple[MemorySpace, Role]]:
        """List ``(space, role)`` for spaces the user owns plus shared-in (deduped).

        Owned spaces resolve to ``owner``; shared-in carry the member's actual
        ``viewer``/``editor`` grant, so the SPA can render accurate affordances
        without a follow-up call per space.
        """
        result: List[Tuple[MemorySpace, Role]] = []
        seen: set[str] = set()
        for s in self.repository.list_owned(user_id):
            result.append((s, "owner"))
            seen.add(s.space_id)
        if user_email:
            for space_id in self.repository.list_member_space_ids(user_email):
                if space_id in seen:
                    continue
                shared = self.repository.get_space(space_id)
                if shared is None:
                    continue
                member = self.repository.get_member(space_id, user_email)
                result.append((shared, member.permission if member else "viewer"))
                seen.add(space_id)
        return sorted(result, key=lambda t: t[0].created_at)

    def export_space(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> MemorySpaceExport:
        """Gather the full readable corpus of a space for download (viewer+).

        Reads the manifest once and pulls every entry's bytes from the
        content-addressed store — the loss-free "own your data" export (§9).
        The app-api layer turns this into a streamed ``.zip``. Members are
        included only for editor+ callers (mirrors :meth:`list_members`); a
        viewer exports the content they can read without the grant list.
        """
        space, role = self._require(space_id, user_id, user_email, "viewer")
        index_text = ""
        if space.index_s3_key:
            index_text = self.store.get(space.index_s3_key).decode("utf-8")
        index = self.repository.get_index(space_id)
        files = [(ref, self.store.get(ref.s3_key)) for ref in index.entries]
        members = (
            self.repository.list_members(space_id)
            if _ROLE_RANK[role] >= _ROLE_RANK["editor"]
            else []
        )
        # One read per file; a space holds tens of files at the per-file cap.
        provenance = (
            {ref.slug: self.repository.get_provenance(space_id, ref.slug) for ref in index.entries}
            if space.file_format == "canonical"
            else {}
        )
        return MemorySpaceExport(
            space=space,
            role=role,
            index_text=index_text,
            files=files,
            members=members,
            provenance=provenance,
        )

    def delete_space(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> None:
        """Delete a space (owner only): all rows and every stored object.

        Objects are gathered from the manifest, the version history and a
        listing of the space's prefix, so neither old versions nor orphans
        from interrupted writes survive the space.
        """
        self._require_own_space(space_id, user_id, user_email, "owner", allow_orphaned_assistant=True)
        self._purge(space_id)
        logger.info("memory-spaces: deleted space=%s by user=%s", space_id, user_id)

    def purge_project_space(self, space_id: str) -> None:
        """Delete a project's space with no permission check (the project's purge).

        Tolerates a space that is already gone, so a retried project purge
        passes through. Refuses a personal space: only a project space may be
        deleted on the project's say-so.
        """
        space = self.repository.get_space(space_id)
        if space is None:
            return
        if not space.is_project_space:
            raise MemorySpaceError(f"memory space '{space_id}' does not belong to a project")
        self._purge(space_id)
        logger.info("memory-spaces: purged project space=%s project=%s", space_id, space.project_id)

    def purge_assistant_space(self, space_id: str, *, assistant_id: str, owner_id: str) -> bool:
        """Delete a personal assistant's space with its copy (``DELETE /assistant``).

        No role check beyond the match: the caller has just deleted their own copy,
        and the space must be that copy's and theirs. ``False`` when it is not (or is
        already gone), and nothing is deleted.
        """
        space = self.repository.get_space(space_id)
        if space is None or space.assistant_id != assistant_id or space.owner_id != owner_id:
            return False
        self._purge(space_id)
        logger.info("memory-spaces: purged assistant space=%s assistant=%s", space_id, assistant_id)
        return True

    def rename_project_space(self, space_id: str, name: str) -> None:
        """Give a project's shared space the project's new name (no permission check)."""
        space = self.repository.get_space(space_id)
        if space is None or not space.is_project_space or not name.strip():
            return
        if space.name != name.strip():
            space.name = name.strip()
            space.updated_at = _now_iso()
            self.repository.put_space(space)

    def _purge(self, space_id: str) -> None:
        keys = self._referenced_keys(space_id)
        try:
            keys.update(self.store.list_keys(space_id))
        except MemorySpaceStoreError:
            logger.warning("memory-spaces: could not list objects of space=%s; deleting referenced ones", space_id)
        for key in keys:
            self.store.delete(key)
        self.repository.delete_space(space_id)

    def leave_space(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> None:
        """Drop the caller's own grant on a space shared with them.

        A member removes *their own* access — no owner action required (the
        "forget-me on a shared-in space = leave" case from the governance
        section). The owner cannot leave; they delete the space instead.
        """
        space, role = self.resolve_permission(space_id, user_id, user_email)
        if space is None:
            raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
        if space.is_project_space:
            self._require_own_space(space_id, user_id, user_email, "viewer")
        if role == "owner":
            raise MemorySpaceError(
                "the owner cannot leave a space; delete it instead"
            )
        if role is None or not user_email:
            raise MemorySpacePermissionError(
                f"you are not a member of memory space '{space_id}'"
            )
        self.repository.delete_member(space_id, user_email)
        logger.info("memory-spaces: user=%s left space=%s", user_id, space_id)

    # ---- consolidation (A6) --------------------------------------------

    def consolidate(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str] = None,
        *,
        apply_gc: bool = True,
        strip_dead_links: bool = False,
    ) -> ConsolidationReport:
        """Deterministic consolidation (health) pass over a space (editor+).

        Auto-fixes storage hygiene — orphaned content-addressed objects (no
        manifest/index reference) are deleted when ``apply_gc``. Everything that
        needs judgment is reported, not mutated: duplicate content across slugs,
        dead ``[[slug]]`` wikilinks in MEMORY.md, and over-cap entry counts. It
        never merges or evicts entries — that's the LLM pass (Workstream B) that
        extends this seam. ``strip_dead_links`` opts into one safe edit: unlink
        dead ``[[slug]]`` pointers (they point nowhere), preserving the prose.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        index = self.repository.get_index(space_id)
        entries = index.entries
        slugs = {e.slug for e in entries}

        cap = _index_cap()

        # Duplicate detection: more than one slug sharing a content hash.
        by_hash: Dict[str, List[str]] = {}
        for e in entries:
            by_hash.setdefault(e.content_hash, []).append(e.slug)
        duplicate_groups = sorted(
            (sorted(s) for s in by_hash.values() if len(s) > 1),
            key=lambda g: g[0],
        )

        # Dead-link detection over the MEMORY.md text.
        index_text = ""
        if space.index_s3_key:
            index_text = self.store.get(space.index_s3_key).decode("utf-8")
        referenced = {m.strip() for m in _WIKILINK_RE.findall(index_text)}
        dead_links = sorted(ref for ref in referenced if ref and ref not in slugs)

        stripped = False
        if strip_dead_links and dead_links and space.index_s3_key:
            new_text = index_text
            for ref in dead_links:
                new_text = new_text.replace(f"[[{ref}]]", ref)
            if new_text != index_text:
                self.update_index(space_id, user_id, user_email, new_text)
                space = self.repository.get_space(space_id) or space
                stripped = True

        # Orphaned-object GC: keys under the space prefix that no entry or the
        # index pointer references (leaks from crashed/raced writes). Safe —
        # unreferenced content is invisible to every read path.
        orphans_deleted = 0
        if apply_gc:
            # Old versions are referenced by their FILEVER rows, not orphans.
            referenced_keys = self._referenced_keys(space_id, index=index, space=space)
            for key in self.store.list_keys(space_id):
                if key not in referenced_keys:
                    self.store.delete(key)
                    orphans_deleted += 1

        logger.info(
            "memory-spaces: consolidated space=%s entries=%d orphans=%d "
            "dups=%d dead_links=%d stripped=%s",
            space_id,
            len(entries),
            orphans_deleted,
            len(duplicate_groups),
            len(dead_links),
            stripped,
        )
        return ConsolidationReport(
            space_id=space_id,
            entry_count=len(entries),
            index_cap=cap,
            over_cap=len(entries) > cap,
            orphans_deleted=orphans_deleted,
            duplicate_groups=duplicate_groups,
            dead_links=dead_links,
            stripped_dead_links=stripped,
        )

    # ---- sharing -------------------------------------------------------

    def share(
        self,
        space_id: str,
        actor_id: str,
        actor_email: Optional[str],
        grantee_email: str,
        permission: ShareRole = "viewer",
    ) -> SpaceMember:
        """Grant ``grantee_email`` a role on the space (owner only)."""
        self._require_own_space(space_id, actor_id, actor_email, "owner")
        if permission not in ("viewer", "editor"):
            raise MemorySpaceError(f"invalid share permission '{permission}'")
        member = SpaceMember(
            email=grantee_email.strip().lower(),
            permission=permission,
            created_at=_now_iso(),
        )
        self.repository.put_member(space_id, member)
        self._touch(space_id)
        return member

    def update_share(
        self,
        space_id: str,
        actor_id: str,
        actor_email: Optional[str],
        grantee_email: str,
        permission: ShareRole,
    ) -> SpaceMember:
        """Change an existing grant's role (owner only), preserving its origin.

        Distinct from :meth:`share` (upsert-create) so a PATCH gets proper
        not-found semantics and keeps the original ``created_at``.
        """
        self._require_own_space(space_id, actor_id, actor_email, "owner")
        if permission not in ("viewer", "editor"):
            raise MemorySpaceError(f"invalid share permission '{permission}'")
        existing = self.repository.get_member(space_id, grantee_email)
        if existing is None:
            raise MemorySpaceNotFoundError(
                f"'{grantee_email}' is not a member of memory space '{space_id}'"
            )
        member = SpaceMember(
            email=grantee_email.strip().lower(),
            permission=permission,
            created_at=existing.created_at,
        )
        self.repository.put_member(space_id, member)
        self._touch(space_id)
        return member

    def revoke(
        self,
        space_id: str,
        actor_id: str,
        actor_email: Optional[str],
        grantee_email: str,
    ) -> None:
        """Remove a grant (owner only)."""
        self._require_own_space(space_id, actor_id, actor_email, "owner")
        self.repository.delete_member(space_id, grantee_email)
        self._touch(space_id)

    def list_members(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> List[SpaceMember]:
        """List a space's shared grants (owner or editor)."""
        self._require(space_id, user_id, user_email, "editor")
        return self.repository.list_members(space_id)

    # ---- index (MEMORY.md) ---------------------------------------------

    def read_index(
        self, space_id: str, user_id: str, user_email: Optional[str] = None
    ) -> str:
        space, _ = self._require(space_id, user_id, user_email, "viewer")
        if not space.index_s3_key:
            return ""
        return self.store.get(space.index_s3_key).decode("utf-8")

    def read_project_space_index(
        self, space_id: str, *, project_id: str, scope: MemoryScope, user_id: str
    ) -> str:
        """A project space's ``MEMORY.md`` for a caller whose project role is already settled.

        The project harness's turn path, which has resolved the caller as a
        member of an active project before it gets here. It skips
        :meth:`resolve_permission` (a project META and a ``MEMBER#`` read) and
        checks instead that the space is the one the project points at:
        ``scope`` and ``project_id`` must match, and a ``personal_in_project``
        space must belong to ``user_id``. Anything else reads as not found.
        """
        space = self.repository.get_space(space_id)
        if (
            space is None
            or space.scope != scope
            or space.project_id != project_id
            or (scope == "personal_in_project" and space.user_id != user_id)
        ):
            raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
        if not space.index_s3_key:
            return ""
        return self.store.get(space.index_s3_key).decode("utf-8")

    def read_assistant_space_index(self, space_id: str, *, assistant_id: str, user_id: str) -> str:
        """A personal assistant's ``MEMORY.md`` for its owner's turn (personal-assistants §6.1).

        The turn path, which has already resolved the caller as the copy's owner
        (only its owner can run it). Like :meth:`read_project_space_index` it skips
        :meth:`resolve_permission` and checks the space instead: it must be marked
        with this copy and owned by ``user_id``. Anything else reads as not found.
        One ``GetItem`` and one ``GetObject``.
        """
        space = self.repository.get_space(space_id)
        if (
            space is None
            or space.assistant_id != assistant_id
            or space.owner_id != user_id
            or space.is_project_space
        ):
            raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
        if not space.index_s3_key:
            return ""
        return self.store.get(space.index_s3_key).decode("utf-8")

    def update_index(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        body: str,
    ) -> MemorySpace:
        """Replace the MEMORY.md index text (editor+); see :meth:`save_index`."""
        return self.save_index(space_id, user_id, user_email, body).space

    def save_index(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        body: str,
        *,
        base_content_hash: Optional[str] = None,
    ) -> IndexSaveResult:
        """Replace the MEMORY.md index text (editor+), with what the caller should hear about it.

        In a canonical space the index's links are checked like a file's: a
        new link to nothing fails, one it already had is tolerated. In a
        project's spaces the lines it didn't have before go through the content
        check (2.7), since the index is what every task loads.

        ``base_content_hash`` is the hash of the index ``body`` was derived from
        (of ``""`` for a space without one). An index that has moved on since,
        such as a line a teammate's new file added, is a conflict rather than a
        silent overwrite, and the write itself is conditional on it.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        moved = MemorySpaceConcurrencyError(
            "MEMORY.md was changed by someone else since it was read. Read it again and retry."
        )
        if base_content_hash is not None:
            current_hash = space.index_content_hash if space.index_s3_key else compute_content_hash(b"")
            if current_hash != base_content_hash:
                raise moved
        lint: List[LintFinding] = []
        settings = lint_settings()
        mode = lint_mode_for(space.scope, settings, assistant=space.is_assistant_space)
        if space.file_format == "canonical" or mode != "off":
            previous = self.store.get(space.index_s3_key).decode("utf-8") if space.index_s3_key else ""
            if space.file_format == "canonical":
                try:
                    validate_index_links(body, self.repository.get_index(space_id).entries, previous_text=previous)
                except MemoryFormatError as exc:
                    raise MemoryValidationError.from_format_error(exc) from exc
            if mode != "off":
                lint = lint_index(body, previous, settings)
                if mode == "block" and lint:
                    raise MemoryValidationError(block_message(lint), code="lint_blocked")
        content = self._encode(body)
        old_key = space.index_s3_key
        new_key = self.store.put(
            space_id=space_id, content=content, content_type="text/markdown"
        )
        old_hash = space.index_content_hash
        space.index_s3_key = new_key
        space.index_content_hash = compute_content_hash(content)
        space.updated_at = _now_iso()
        if base_content_hash is None:
            self.repository.put_space(space)
        else:
            try:
                self.repository.put_space_if_index_unchanged(space, old_hash)
            except OptimisticLockError:
                if new_key != old_key and not self._key_in_use(space_id, new_key):
                    self.store.delete(new_key)
                raise moved from None
        if old_key and old_key != new_key and not self._key_in_use(space_id, old_key):
            self.store.delete(old_key)
        return IndexSaveResult(space=space, warnings=warning_messages(lint), lint=lint)

    def add_index_link(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        ref: MemoryEntryRef,
        *,
        max_tokens: int,
    ) -> IndexLinkOutcome:
        """Append ``- [[slug]] — description`` to ``MEMORY.md`` for a file it doesn't link yet (editor+).

        For a project harness's ``memory_save`` of a new file: only the index is
        injected into a turn, and a model told to index its own saves usually
        forgets (the 2026-10 team simulation, G2). Nothing is written when:

        - the index already links the file by name or alias (``already_linked``);
        - the line would push the index past ``max_tokens``, the budget it is
          injected under, where it would be truncated away (``over_budget``).
          Estimated exactly as the injection does, after anchors are stripped.

        The line is appended last, the index's other text kept byte for byte.
        A template starter with nothing written under it is replaced by its
        heading: its placeholder prose would otherwise be injected every turn.
        The write is conditional on the index the line was added to, so two
        members creating files at once keep both lines; the index is not
        versioned, so no ``FILEVER`` row is written.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        return self._add_index_line(space, ref, max_tokens=max_tokens)

    def _add_index_line(
        self, space: Optional[MemorySpace], ref: MemoryEntryRef, *, max_tokens: int, collect: bool = True
    ) -> IndexLinkOutcome:
        """:meth:`add_index_link` once the caller's access is settled.

        ``collect=False`` leaves the replaced index object in the bucket (the
        maintenance worker may put objects but not delete them); ``consolidate``
        reclaims it.
        """
        space_id = space.space_id if space is not None else ""
        names = {ref.slug.casefold(), *(a.casefold() for a in ref.aliases)}
        line = _index_line(ref.slug, ref.description)
        for attempt in range(_MAX_MANIFEST_RETRIES):
            if attempt:
                space = self.repository.get_space(space_id)
            if space is None:
                raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
            previous = self.store.get(space.index_s3_key).decode("utf-8") if space.index_s3_key else ""
            if any(name.casefold() in names for name in extract_links(previous)):
                return "already_linked"
            text = _append_index_line(_without_starter(previous, space.template), line)
            if estimate_tokens(strip_anchors(text)) > max_tokens:
                return "over_budget"
            content = self._encode(text)
            old_key, old_hash = space.index_s3_key, space.index_content_hash
            new_key = self.store.put(space_id=space_id, content=content, content_type="text/markdown")
            space.index_s3_key = new_key
            space.index_content_hash = compute_content_hash(content)
            space.updated_at = _now_iso()
            try:
                self.repository.put_space_if_index_unchanged(space, old_hash)
            except OptimisticLockError:
                if collect and new_key != old_key and not self._key_in_use(space_id, new_key):
                    self.store.delete(new_key)
                continue
            if collect and old_key and old_key != new_key and not self._key_in_use(space_id, old_key):
                self.store.delete(old_key)
            return "added"
        raise MemorySpaceConcurrencyError(
            f"the index of memory space '{space_id}' is being edited concurrently; retry the write"
        )

    def remove_index_link(self, space_id: str, user_id: str, user_email: Optional[str], slug: str) -> bool:
        """Drop ``MEMORY.md``'s own line for a deleted file (editor+). Returns whether one was removed.

        Only a list line that starts with ``[[slug]]`` (the line ``add_index_link``
        writes, or one shaped like it) goes; a mention anywhere else stays, as a
        dead link the next index save warns about. Without this a deleted file
        kept its line in the block every task loads, and the assistant went
        looking for it. The write is conditional on the index it read, like
        ``add_index_link``.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        return self._remove_index_line(space, slug)

    def _remove_index_line(self, space: Optional[MemorySpace], slug: str, *, collect: bool = True) -> bool:
        """:meth:`remove_index_link` once the caller's access is settled (``collect`` as for :meth:`_add_index_line`)."""
        space_id = space.space_id if space is not None else ""
        pattern = _own_line_pattern(slug)
        for attempt in range(_MAX_MANIFEST_RETRIES):
            if attempt:
                space = self.repository.get_space(space_id)
            if space is None:
                raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
            previous = self.store.get(space.index_s3_key).decode("utf-8") if space.index_s3_key else ""
            lines = previous.split("\n")
            kept = [line for line in lines if not pattern.match(line)]
            if len(kept) == len(lines):
                return False
            content = self._encode("\n".join(kept))
            old_key, old_hash = space.index_s3_key, space.index_content_hash
            new_key = self.store.put(space_id=space_id, content=content, content_type="text/markdown")
            space.index_s3_key = new_key
            space.index_content_hash = compute_content_hash(content)
            space.updated_at = _now_iso()
            try:
                self.repository.put_space_if_index_unchanged(space, old_hash)
            except OptimisticLockError:
                if collect and new_key != old_key and not self._key_in_use(space_id, new_key):
                    self.store.delete(new_key)
                continue
            if collect and old_key and old_key != new_key and not self._key_in_use(space_id, old_key):
                self.store.delete(old_key)
            return True
        raise MemorySpaceConcurrencyError(
            f"the index of memory space '{space_id}' is being edited concurrently; retry the write"
        )

    def index_saved_file(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        result: SaveResult,
        *,
        max_tokens: int,
    ) -> Optional[IndexSyncOutcome]:
        """Keep a just-saved file's ``MEMORY.md`` line in step with it (editor+). None: nothing to do.

        A new file gets its line (:meth:`add_index_link`). An update whose
        description changed has its own line rewritten to the new description
        (:meth:`refresh_index_link`): the index is the one part of a space every
        conversation sees, and a line left naming the old value was answered
        over the file itself (the 2026-10-15 QA pass, 3 of 3). An update that
        keeps its description leaves the index byte for byte, so it costs the
        cached prompt prefix nothing.
        """
        ref = result.ref
        if result.renamed_from is not None:
            # A renamed file's line follows it, wherever the index has one.
            return self.refresh_index_link(
                space_id, user_id, user_email, ref, max_tokens=max_tokens, previous_slug=result.renamed_from
            )
        if ref.version == 1:
            return self.add_index_link(space_id, user_id, user_email, ref, max_tokens=max_tokens)
        if " ".join((ref.description or "").split()) == " ".join((result.previous_description or "").split()):
            return None
        return self.refresh_index_link(space_id, user_id, user_email, ref, max_tokens=max_tokens)

    def refresh_index_link(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        ref: MemoryEntryRef,
        *,
        max_tokens: int,
        previous_slug: Optional[str] = None,
    ) -> Literal["refreshed", "link_only", "not_linked"]:
        """Rewrite ``MEMORY.md``'s own line for ``ref`` (one starting ``[[slug]]``) to its current description (editor+).

        The line is replaced where it stands, so the rest of the index keeps its
        bytes and order. A file the index gives no line of its own is left out
        (``not_linked``): a member who took it out meant it. If the new line
        would push the index past ``max_tokens``, it just links the file
        (``link_only``), which drops the old value without being cut off. The
        write is conditional on the index it read, like :meth:`add_index_link`.
        ``previous_slug``: the line to rewrite is a renamed file's old one.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        linked = previous_slug or ref.slug
        pattern = _own_line_pattern(linked)
        for attempt in range(_MAX_MANIFEST_RETRIES):
            if attempt:
                space = self.repository.get_space(space_id)
            if space is None:
                raise MemorySpaceNotFoundError(f"Memory space '{space_id}' not found")
            previous = self.store.get(space.index_s3_key).decode("utf-8") if space.index_s3_key else ""
            if not any(pattern.match(line) for line in previous.split("\n")):
                return "not_linked"
            outcome: Literal["refreshed", "link_only"] = "refreshed"
            text = _with_own_line(previous, linked, _index_line(ref.slug, ref.description))
            if estimate_tokens(strip_anchors(text)) > max_tokens:
                outcome = "link_only"
                text = _with_own_line(previous, linked, _index_line(ref.slug, ""))
            if text == previous:
                return outcome
            content = self._encode(text)
            old_key, old_hash = space.index_s3_key, space.index_content_hash
            new_key = self.store.put(space_id=space_id, content=content, content_type="text/markdown")
            space.index_s3_key = new_key
            space.index_content_hash = compute_content_hash(content)
            space.updated_at = _now_iso()
            try:
                self.repository.put_space_if_index_unchanged(space, old_hash)
            except OptimisticLockError:
                if new_key != old_key and not self._key_in_use(space_id, new_key):
                    self.store.delete(new_key)
                continue
            if old_key and old_key != new_key and not self._key_in_use(space_id, old_key):
                self.store.delete(old_key)
            return outcome
        raise MemorySpaceConcurrencyError(
            f"the index of memory space '{space_id}' is being edited concurrently; retry the write"
        )

    # ---- entries -------------------------------------------------------

    def list_entries(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str] = None,
        *,
        entry_type: Optional[EntryType] = None,
        where: Optional[Dict[str, Any]] = None,
    ) -> List[MemoryEntryRef]:
        """List manifest entries, optionally filtered by type and indexed fields.

        ``where`` matches dotted keys against each entry's ``indexed`` map by
        exact equality (operator queries like ``"<7d"`` are PR-2). This is the
        "who owes what" path — a manifest scan, never a body load.
        """
        self._require(space_id, user_id, user_email, "viewer")
        entries = self.repository.get_index(space_id).entries
        if entry_type is not None:
            entries = [e for e in entries if e.entry_type == entry_type]
        if where:
            entries = [
                e
                for e in entries
                if all(_get_nested(e.indexed, k) == v for k, v in where.items())
            ]
        return entries

    def read_entry(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
    ) -> str:
        self._require(space_id, user_id, user_email, "viewer")
        ref = self._find_ref(space_id, slug)
        if ref is None:
            raise MemoryEntryNotFoundError(
                f"entry '{slug}' not found in space '{space_id}'"
            )
        return self.store.get(ref.s3_key).decode("utf-8")

    def read_entry_for_page(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
    ) -> Tuple[str, List[LintFinding]]:
        """:meth:`read_entry` for the Memory page, with the content check of an assistant's space.

        A personal assistant's headless runs save what they read in mail and issues,
        and nobody reviews those saves, so the page its owner reads is where the
        check's findings are shown (personal-assistants §6.1). Other spaces get none.
        """
        space, _ = self._require(space_id, user_id, user_email, "viewer")
        ref = self._find_ref(space_id, slug)
        if ref is None:
            raise MemoryEntryNotFoundError(
                f"entry '{slug}' not found in space '{space_id}'"
            )
        content = self.store.get(ref.s3_key).decode("utf-8")
        if not space.is_assistant_space:
            return content, []
        try:
            items = parse_file(content).items
        except MemoryFormatError:
            items = []
        return content, lint_for_read(space.scope, items, ref.description or "", assistant=True)

    def write_entry(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        body: str,
        *,
        entry_type: EntryType = "fact",
        description: Optional[str] = "",
        indexed: Optional[Dict[str, Any]] = None,
        aliases: Optional[List[str]] = None,
        reason: FileVersionReason = "edit",
    ) -> MemoryEntryRef:
        """Create or replace an entry (editor+); see :meth:`save_entry`."""
        return self.save_entry(
            space_id,
            user_id,
            user_email,
            slug,
            body,
            entry_type=entry_type,
            description=description,
            indexed=indexed,
            aliases=aliases,
            reason=reason,
        ).ref

    def save_entry(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        body: str,
        *,
        entry_type: EntryType = "fact",
        description: Optional[str] = None,
        indexed: Optional[Dict[str, Any]] = None,
        aliases: Optional[List[str]] = None,
        reason: FileVersionReason = "edit",
        proposal_id: Optional[str] = None,
        context: Optional[SaveContext] = None,
        restorable: Sequence[str] = (),
        run_id: Optional[str] = None,
        base_content_hash: Optional[str] = None,
        replaces: Optional[str] = None,
    ) -> SaveResult:
        """Create or replace an entry through the save pipeline (§4.3), editor+.

        1–4. Validate: reserved and well-formed name; in a canonical space the
             whole file (frontmatter, collisions, anchors, links).
        5.   Count tokens once (CountTokens, ~80 ms) and apply the thresholds.
        7.   Write the object, swap the manifest conditionally, then write the
             ``FILEVER`` row. The swap is the commit point: version numbers
             are assigned inside it, so they cannot collide, and a crash after
             it loses at most one history row, never content.

        Nothing is written unless every check passes. Replaced objects are
        kept: their version rows still reference them.

        ``description=None`` keeps a canonical file's description; a freeform
        entry treats it as empty, as it always has. ``base_content_hash`` is the
        version ``body`` was derived from (``NEW_FILE`` for a file that must not
        exist yet); a file that has moved on since is a conflict rather than a
        silent overwrite.

        ``replaces`` renames: ``body`` is the file of that name saved as ``slug``,
        which must be free. One manifest swap takes the old name out and puts the
        new one in, so no moment has both or neither. The file keeps its anchors,
        pins, provenance, history and ``created``, and the old name becomes an
        alias, so ``[[old]]`` links still resolve. ``base_content_hash`` is then
        the old file's. Canonical spaces only.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        return self._save(
            space, user_id, user_email, slug, body,
            entry_type=entry_type, description=description, indexed=indexed, aliases=aliases, reason=reason,
            proposal_id=proposal_id, context=context, restorable=restorable, run_id=run_id,
            base_content_hash=base_content_hash, replaces=replaces,
        )

    def apply_maintenance(
        self,
        space_id: str,
        *,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        result: CompactionResult,
        run_id: str,
        base_content_hash: str,
        index_budget: int,
    ) -> SaveResult:
        """Save a maintenance run's changes to a member's own file (Shared Projects 2.6b).

        Called by the maintenance worker, which holds no user session: it
        checked that the space is the requester's and that they are still a
        member of an active project. The save is conditional on the file still
        being the one the run snapshotted (``base_content_hash``), so an edit
        made while the run was planning is never overwritten. Items that leave
        go to the archive with their maintenance reason; a split's new files
        are created first (2.6c, :meth:`_apply_compaction`). The worker can't
        delete objects, so nothing is collected here.
        """
        space = self.repository.get_space(space_id)
        if space is None:
            raise MemorySpaceNotFoundError(f"memory space '{space_id}' not found")
        if space.scope != "personal_in_project" or space.user_id != user_id:
            raise MemorySpacePermissionError("Maintenance changes are saved directly only to a member's own memory.")
        return self._apply_compaction(
            space, user_id, user_email, slug, result,
            base_content_hash=base_content_hash, index_budget=index_budget, collect=False, run_id=run_id,
        )

    def _apply_compaction(
        self,
        space: MemorySpace,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        result: CompactionResult,
        *,
        base_content_hash: str,
        index_budget: int,
        collect: bool,
        proposal_id: Optional[str] = None,
        run_id: Optional[str] = None,
        context: Optional[SaveContext] = None,
    ) -> SaveResult:
        """Save a maintenance result (``reason: maintenance``): the files its splits create, then the file.

        The new files go first, so the pointer items the file gains link to
        files that exist. Then the file, conditional on ``base_content_hash``;
        if that save fails, the new files are discarded again (their items are
        still in the file), so a conflict leaves the space as it was. Moved
        items keep their anchors and provenance, plus where they came from, and
        aren't archived: they haven't left the space. New files join
        ``MEMORY.md`` last, under ``index_budget``; a full index leaves them
        reachable through the pointer in the file they came from.
        """
        space_id = space.space_id
        current = self._find_ref(space_id, slug)
        if current is None or current.content_hash != base_content_hash:
            raise MemorySpaceConcurrencyError(
                f"'{slug}' was changed by someone else while this save was in progress. Read it again and retry."
            )
        ctx = context or SaveContext()
        actor, now = _normalize_email(user_email), _now_iso()
        provenance = self.repository.get_provenance(space_id, slug) if result.new_files else {}
        created: List[MemoryEntryRef] = []
        try:
            for new in result.new_files:
                if self._find_ref(space_id, new.slug) is not None:
                    raise MemoryValidationError(
                        f"A file named '{new.slug}' already exists, so items can't move to it.", code="name_collision"
                    )
                moved = {
                    i.anchor: (provenance.get(i.anchor) or ItemProvenance()).model_copy(
                        update={"moved_from": slug, "moved_by": actor or None, "moved_at": now}
                    )
                    for i in new.items if i.anchor
                }
                made = self._save(
                    space, user_id, user_email, new.slug, render_items(new.items),
                    description=new.description, reason="maintenance", proposal_id=proposal_id, run_id=run_id,
                    restorable=list(moved), context=SaveContext(moved=moved),
                )
                created.append(made.ref)
            saved = self._save(
                space, user_id, user_email, slug, render_items(result.items, allow_new=True),
                reason="maintenance", proposal_id=proposal_id, run_id=run_id,
                base_content_hash=base_content_hash,
                context=replace(ctx, archive_reasons=dict(result.archive), not_archived=ctx.not_archived | result.moved),
            )
        except Exception:
            for ref in created:
                try:
                    self.discard_file(space_id, ref.slug, delete_objects=collect)
                except Exception:
                    logger.warning("Could not roll back new file '%s' in %s", ref.slug, space_id, exc_info=True)
            raise
        saved.created = created
        for ref in created:
            try:
                saved.created_indexed[ref.slug] = self._add_index_line(
                    self.repository.get_space(space_id), ref, max_tokens=index_budget, collect=collect
                )
            except Exception:
                logger.warning("Could not index new file '%s' in %s", ref.slug, space_id, exc_info=True)
        return saved

    def discard_file(
        self, space_id: str, slug: str, *, delete_objects: bool, expected_hash: Optional[str] = None
    ) -> None:
        """Take a file a split created out of the space again, without archiving its items (2.6c).

        For a rollback, or an undo that has already put the items back where
        they came from, so nothing is lost. Its history, provenance and read
        counts go with it, and its own ``MEMORY.md`` line. ``expected_hash``
        makes it conditional on the file being unchanged. ``delete_objects``
        collects objects nothing else references (the maintenance worker can't
        delete; ``consolidate`` reclaims what it leaves).
        """

        def apply(index: MemoryIndex) -> List[MemoryEntryRef]:
            removed = [e for e in index.entries if e.slug == slug]
            if not removed:
                raise MemoryEntryNotFoundError(f"entry '{slug}' not found in space '{space_id}'")
            if expected_hash is not None and removed[0].content_hash != expected_hash:
                raise MemorySpaceConcurrencyError(f"'{slug}' changed since; it was left as it is.")
            index.entries = [e for e in index.entries if e.slug != slug]
            return removed

        removed, final_index = self._mutate_index(space_id, apply)
        versions = self.repository.delete_file_versions(space_id, slug)
        for cleanup in (self.repository.delete_provenance, self.repository.delete_retrieval_stats):
            try:
                cleanup(space_id, slug)
            except Exception:
                logger.warning("Could not clean up discarded file '%s' in %s", slug, space_id, exc_info=True)
        try:
            self._remove_index_line(self.repository.get_space(space_id), slug, collect=delete_objects)
        except Exception:
            logger.warning("Could not drop the index line of discarded file '%s' in %s", slug, space_id, exc_info=True)
        if delete_objects:
            candidates = {prev.s3_key for prev in removed}
            candidates.update(content_key(space_id, v.content_hash) for v in versions)
            for key in candidates - self._referenced_keys(space_id):
                self.store.delete(key)

    def _save(
        self,
        space: MemorySpace,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        body: str,
        *,
        entry_type: EntryType = "fact",
        description: Optional[str] = None,
        indexed: Optional[Dict[str, Any]] = None,
        aliases: Optional[List[str]] = None,
        reason: FileVersionReason = "edit",
        proposal_id: Optional[str] = None,
        context: Optional[SaveContext] = None,
        restorable: Sequence[str] = (),
        run_id: Optional[str] = None,
        base_content_hash: Optional[str] = None,
        replaces: Optional[str] = None,
    ) -> SaveResult:
        """:meth:`save_entry` once the caller's access is settled."""
        space_id = space.space_id
        canonical = space.file_format == "canonical"
        now = _now_iso()
        moved = MemorySpaceConcurrencyError(
            f"'{replaces or slug}' was changed by someone else while this save was in progress. Read it again and retry."
        )
        # Before validation: ``body`` was derived from that version, so against a
        # newer one its anchors may not even exist, and that's a conflict, not bad input.
        # ``NEW_FILE`` (``""``) is the base of a file that doesn't exist yet.
        if base_content_hash is not None:
            base = self._find_ref(space_id, replaces or slug)
            if (base.content_hash if base is not None else NEW_FILE) != base_content_hash:
                raise moved
        prepared = self._prepare_save(
            space, slug, body, description=description, aliases=aliases, now=now, restorable=restorable,
            # Items a split moves keep their text: they were checked when they were written.
            lint_skip=set(context.moved) if context else (),
            replaces=replaces,
        )
        if base_content_hash is not None and (
            prepared.current_ref.content_hash if prepared.current_ref is not None else NEW_FILE
        ) != base_content_hash:
            raise moved
        result = self._commit_save(
            space_id, user_id, prepared, canonical=canonical, entry_type=entry_type,
            description=description, indexed=indexed, now=now, reason=reason, proposal_id=proposal_id,
            run_id=run_id,
        )
        if canonical:
            self._record_items(space, prepared, result, actor=_normalize_email(user_email), now=now, context=context)
        return result

    def _prepare_save(
        self,
        space: MemorySpace,
        slug: str,
        body: str,
        *,
        description: Optional[str],
        aliases: Optional[List[str]],
        now: str,
        restorable: Sequence[str] = (),
        extra_files: Sequence[FileTarget] = (),
        lint_skip: Collection[str] = (),
        replaces: Optional[str] = None,
    ) -> PreparedSave:
        """§4.3 steps 1–6 against the current manifest: validate, lint, render, count. Writes nothing.

        A save may not drop a pinned item (2.5a-2): the pin is how a member says
        "keep this", so dropping it takes an unpin first. ``extra_files`` are
        files a pending split would create (2.6c), so a pointer to one resolves.

        Content lint (step 6, 2.7) runs in a project's spaces only, before the
        token count, so a refused save never pays for one. It reads the items
        whose text this save adds or changes (``lint_skip`` names anchors that
        keep text checked elsewhere) and a changed description; ``block`` refuses
        a new finding, and every finding is a warning otherwise.
        """
        space_id = space.space_id
        canonical = space.file_format == "canonical"
        try:
            clean_slug = validate_slug(slug, canonical=canonical)
        except MemoryFormatError as exc:
            raise MemoryValidationError.from_format_error(exc) from exc
        if canonical:
            slug = clean_slug

        index = self.repository.get_index(space_id)
        files: List[FileTarget] = list(index.entries)
        if replaces is not None:
            if not canonical:
                raise MemoryValidationError("Renaming a file needs a space that uses the item format.", code="not_canonical")
            try:
                replaces = validate_slug(replaces, canonical=True)
            except MemoryFormatError as exc:
                raise MemoryValidationError.from_format_error(exc) from exc
            if replaces.casefold() == slug.casefold():
                raise MemoryValidationError(
                    f"'{slug}' already has that name. Leave out replaces to save it in place.", code="same_name"
                )
            current_ref = next((e for e in index.entries if e.slug == replaces), None)
            if current_ref is None:
                raise MemoryEntryNotFoundError(f"entry '{replaces}' not found in space '{space_id}'")
            if any(e.slug == slug for e in index.entries):
                raise MemoryValidationError(_taken(slug), code="name_collision")
            files = [e for e in index.entries if e.slug != replaces]
        else:
            current_ref = next((e for e in index.entries if e.slug == slug), None)
        validated: Optional[CanonicalSave] = None
        current_items: Tuple[Item, ...] = ()
        if canonical:
            current = self._current_file(current_ref, current_ref.slug) if current_ref is not None else None
            current_items = current.items if current else ()
            try:
                validated = validate_canonical_save(
                    slug=slug,
                    files=[*files, *extra_files],
                    current=current,
                    text=body,
                    description=description,
                    aliases=aliases,
                    restorable=restorable,
                    renaming_from=replaces,
                )
            except MemoryFormatError as exc:
                raise MemoryValidationError.from_format_error(exc) from exc
            _check_pins_kept(current_ref, validated)
            lint = self._lint_save(space, validated, current, skip=lint_skip)
            version = _next_version(current_ref)
            created = (current.frontmatter.created if current else "") or now
            text = render_file(
                Frontmatter(
                    name=slug,
                    description=validated.description,
                    aliases=validated.aliases,
                    created=created,
                    updated=now,
                    version=version,
                ),
                validated.items,
            )
            warnings = list(validated.warnings) + warning_messages(lint)
        else:
            lint = []
            if aliases:
                raise MemoryValidationError(
                    "Aliases need a space that uses the item format.", code="aliases_unsupported"
                )
            text = body
            warnings = list(freeform_link_warnings(body, index.entries, slug=slug))

        count = self._count_tokens(text)
        hard_cap = file_hard_cap_tokens()
        over_soft = count.tokens >= file_soft_threshold_tokens()
        size_note = f"This file is about {count.tokens:,} tokens; the limit per file is {hard_cap:,}."
        if count.tokens > hard_cap:
            if canonical:
                raise MemoryValidationError(
                    f"{size_note} Split it into smaller files or remove items that are no longer needed.",
                    code="over_hard_cap",
                )
            warnings.append(size_note)
        elif over_soft:
            warnings.append(f"This file is about {count.tokens:,} tokens, close to the {hard_cap:,}-token limit.")
        return PreparedSave(
            slug=slug, text=text, current_ref=current_ref, validated=validated, current_items=current_items,
            warnings=warnings, count=count, over_soft=over_soft, lint=lint, renamed_from=replaces,
        )

    @staticmethod
    def _lint_save(
        space: MemorySpace, validated: CanonicalSave, current: Optional[CurrentFile], *, skip: Collection[str]
    ) -> List[LintFinding]:
        """Step 6: the content check over what this save adds or changes. Raises in ``block`` mode."""
        settings = lint_settings()
        mode = lint_mode_for(space.scope, settings, assistant=space.is_assistant_space)
        if mode == "off":
            return []
        previous = {i.anchor: i.text for i in (current.items if current else ()) if i.anchor}
        findings = lint_description(
            validated.description, current.frontmatter.description if current else "", settings
        ) + lint_items(validated.items, settings, previous=previous, skip=skip)
        new = [f for f in findings if not f.pre_existing]
        if mode == "block" and new:
            raise MemoryValidationError(block_message(new), code="lint_blocked")
        if findings:
            logger.info(
                "memory-lint: space=%s mode=%s findings=%s", space.space_id, mode,
                ",".join(sorted({f.rule for f in findings})),
            )
        return findings

    def _commit_save(
        self,
        space_id: str,
        user_id: str,
        prepared: PreparedSave,
        *,
        canonical: bool,
        entry_type: EntryType,
        description: Optional[str],
        indexed: Optional[Dict[str, Any]],
        now: str,
        reason: FileVersionReason,
        proposal_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> SaveResult:
        """§4.3 step 7: write the object, swap the manifest conditionally, then write ``FILEVER``."""
        slug, text, current_ref = prepared.slug, prepared.text, prepared.current_ref
        validated, warnings, count, over_soft = prepared.validated, prepared.warnings, prepared.count, prepared.over_soft
        renamed_from = prepared.renamed_from
        source = renamed_from or slug
        content = self._encode(text)
        s3_key = self.store.put(space_id=space_id, content=content, content_type="text/markdown")
        ref = MemoryEntryRef(
            slug=slug,
            entry_type=entry_type,
            description=validated.description if validated else (description or ""),
            content_hash=compute_content_hash(content),
            size=len(content),
            s3_key=s3_key,
            updated=now,
            updated_by=user_id,
            indexed=indexed or {},
            aliases=list(validated.aliases) if validated else [],
            tokens=count.tokens,
            tokens_method=count.method,
            item_count=len(validated.items) if validated else None,
        )

        def apply(fresh_index: MemoryIndex) -> Optional[MemoryEntryRef]:
            fresh = next((e for e in fresh_index.entries if e.slug == source), None)
            # The collision check leaves a file's own name out; a rename's target is someone else's.
            if renamed_from is not None and any(e.slug == slug for e in fresh_index.entries):
                raise MemoryValidationError(_taken(slug), code="name_collision")
            if canonical:
                # Validation read one version of this file; another save of the
                # same file since then means the anchors checked are stale.
                if (fresh is None) != (current_ref is None) or (
                    fresh is not None and current_ref is not None and fresh.content_hash != current_ref.content_hash
                ):
                    raise MemorySpaceConcurrencyError(
                        f"'{source}' was changed by someone else while this save was in progress. "
                        "Read it again and retry."
                    )
                try:
                    check_name_collisions(
                        slug, validated.aliases, [e for e in fresh_index.entries if e.slug != source],
                        is_new=current_ref is None or renamed_from is not None,
                    )
                except MemoryFormatError as exc:
                    raise MemoryValidationError.from_format_error(exc) from exc
                # Pins live on the manifest entry, which this save replaces: carry them.
                ref.pinned = list(fresh.pinned) if fresh is not None else []
            ref.version = _next_version(fresh)
            kept = [e for e in fresh_index.entries if e.slug not in (slug, source)]
            kept.append(ref)
            kept.sort(key=lambda e: e.slug)
            fresh_index.entries = kept
            return fresh if fresh is not None and not fresh.version else None

        pre_history, _ = self._mutate_index(space_id, apply)

        if renamed_from is not None:
            self._move_history(space_id, renamed_from, slug)
        if pre_history is not None:
            self._record_version(
                space_id,
                FileVersion(
                    slug=slug,
                    version=1,
                    content_hash=pre_history.content_hash,
                    size=pre_history.size,
                    updated_by=pre_history.updated_by,
                    updated_at=pre_history.updated,
                    reason="baseline",
                ),
            )
        self._record_version(
            space_id,
            FileVersion(
                slug=slug,
                version=ref.version,
                content_hash=ref.content_hash,
                size=ref.size,
                tokens=ref.tokens,
                tokens_method=ref.tokens_method,
                updated_by=user_id,
                updated_at=now,
                reason=reason,
                proposal_id=proposal_id,
                run_id=run_id,
            ),
        )
        return SaveResult(
            ref=ref,
            warnings=warnings,
            minted_anchors=list(validated.minted_anchors) if validated else [],
            removed_anchors=list(validated.removed_anchors) if validated else [],
            archived_links=list(validated.archived_links) if validated else [],
            over_soft_threshold=over_soft,
            lint=list(prepared.lint),
            previous_description=current_ref.description if current_ref is not None else None,
            renamed_from=renamed_from,
        )

    def _move_history(self, space_id: str, old_slug: str, new_slug: str) -> None:
        """A renamed file's ``FILEVER`` rows, re-keyed to its new name. Best-effort, like :meth:`_record_version`.

        Objects are content-addressed, so nothing moves in the store.
        """
        try:
            versions = self.repository.list_file_versions(space_id, old_slug)
            for version in versions:
                self.repository.put_file_version(space_id, version.model_copy(update={"slug": new_slug}))
            if versions:
                self.repository.delete_file_versions(space_id, old_slug)
        except Exception:
            logger.warning(
                "memory-spaces: could not move the history of '%s' to '%s' in space=%s",
                old_slug, new_slug, space_id, exc_info=True,
            )

    def delete_entry(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
    ) -> None:
        """Remove an entry, its version history and its objects (editor+).

        Deleting purges: the file's ``FILEVER`` rows go with it, and every
        object they referenced is deleted unless another entry, version or
        the index shares it (objects are content-addressed). Archive and
        restore arrive with Shared Projects 2.5.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        leaving: List[Tuple[str, str, Optional[ItemProvenance]]] = []
        if space.file_format == "canonical":
            # Its items go to the archive (2.5a-2) before history and objects are purged.
            ref = self._find_ref(space_id, slug)
            if ref is not None:
                try:
                    provenance = self.repository.get_provenance(space_id, slug)
                    leaving = [
                        (i.anchor, i.text, provenance.get(i.anchor))
                        for i in self._current_file(ref, slug).items if i.anchor
                    ]
                except Exception:
                    logger.warning("Could not read '%s' to archive it in %s", slug, space_id, exc_info=True)

        def apply(index: MemoryIndex) -> List[MemoryEntryRef]:
            removed = [e for e in index.entries if e.slug == slug]
            if not removed:
                raise MemorySpaceNotFoundError(
                    f"entry '{slug}' not found in space '{space_id}'"
                )
            index.entries = [e for e in index.entries if e.slug != slug]
            return removed

        removed, final_index = self._mutate_index(space_id, apply)
        if leaving:
            try:
                self._archive(space, slug, leaving, reason="deleted", actor=_normalize_email(user_email), now=_now_iso())
                self.repository.delete_provenance(space_id, slug)
            except Exception:
                logger.warning("Could not archive deleted file '%s' in %s", slug, space_id, exc_info=True)
        versions = self.repository.delete_file_versions(space_id, slug)
        try:
            self.repository.delete_retrieval_stats(space_id, slug)
        except Exception:
            logger.warning("Could not clear the read counts of deleted file '%s' in %s", slug, space_id, exc_info=True)
        candidates = {prev.s3_key for prev in removed}
        candidates.update(content_key(space_id, v.content_hash) for v in versions)
        still_used = self._referenced_keys(space_id, index=final_index)
        for key in candidates - still_used:
            self.store.delete(key)

    # ---- item provenance, archive and pins (Shared Projects 2.5a-2) -------

    def _record_items(
        self,
        space: MemorySpace,
        prepared: PreparedSave,
        result: SaveResult,
        *,
        actor: str,
        now: str,
        context: Optional[SaveContext],
    ) -> None:
        """After a canonical save commits: update each item's provenance, archive what left.

        Best-effort, like the ``FILEVER`` row: the save has committed, and a lost
        provenance write costs attribution, never content (the archive row's
        text also survives in history).
        """
        ctx = context or SaveContext()
        validated = prepared.validated
        if validated is None:
            return
        space_id, slug = space.space_id, prepared.slug
        try:
            before = self.repository.get_provenance(space_id, prepared.renamed_from or slug)
            old_text = {i.anchor: i.text for i in prepared.current_items if i.anchor}
            minted = set(validated.minted_anchors)
            stamp = {
                "source_session_id": ctx.source_session_id,
                "proposal_id": ctx.proposal_id,
                "proposed_by": ctx.proposed_by,
                "approved_by": ctx.approved_by,
            }
            after: Dict[str, ItemProvenance] = {}
            for item in validated.items:
                anchor = item.anchor or ""
                kept = before.get(anchor)
                if anchor in ctx.restored:
                    after[anchor] = ctx.restored[anchor].model_copy(update={"restored_by": actor, "restored_at": now})
                elif anchor in ctx.moved:
                    after[anchor] = ctx.moved[anchor]
                elif anchor in minted:
                    after[anchor] = ItemProvenance(added_by=actor, added_at=now, **stamp)
                elif old_text.get(anchor) != item.text:
                    base = kept or ItemProvenance()
                    after[anchor] = base.model_copy(update={"updated_by": actor, "updated_at": now, **stamp})
                elif kept is not None:
                    after[anchor] = kept
            self.repository.put_provenance(space_id, slug, after)
            leaving = [
                (a, old_text[a], before.get(a))
                for a in validated.removed_anchors
                if a in old_text and a not in ctx.not_archived
            ]
            self._archive(
                space, slug, leaving, reason="removed", actor=actor, now=now, reasons=ctx.archive_reasons
            )
            if prepared.renamed_from is not None:
                self.repository.delete_provenance(space_id, prepared.renamed_from)
                self.repository.delete_retrieval_stats(space_id, prepared.renamed_from)
        except Exception:
            logger.warning("Could not record item provenance for '%s' in space %s", slug, space_id, exc_info=True)

    def _archive(
        self,
        space: MemorySpace,
        slug: str,
        leaving: List[Tuple[str, str, Optional[ItemProvenance]]],
        *,
        reason: str,
        actor: str,
        now: str,
        reasons: Optional[Dict[str, Tuple[str, Optional[str]]]] = None,
    ) -> None:
        """Archive ``leaving`` items. ``reasons`` overrides ``reason`` per anchor, with what replaced it."""
        if not leaving:
            return
        reasons = reasons or {}
        days = archive_retention_days(space.scope)
        moment = datetime.now(timezone.utc)
        until = moment + timedelta(days=days)
        stamp = f"{int(moment.timestamp() * 1000):013d}"
        rows = [
            ArchivedItem(
                archive_id=f"{stamp}-{anchor}",
                slug=slug,
                anchor=anchor,
                text=text,
                reason=reasons.get(anchor, (reason, None))[0],
                archived_by=actor,
                archived_at=now,
                restorable_until=until.isoformat(),
                provenance=prov,
                superseded_by=reasons.get(anchor, (reason, None))[1],
            )
            for anchor, text, prov in leaving
        ]
        self.repository.put_archived_items(space.space_id, rows, ttl=int(until.timestamp()))

    def read_file_items(
        self, space_id: str, user_id: str, user_email: Optional[str], slug: str
    ) -> Tuple[MemoryEntryRef, Tuple[Item, ...], Dict[str, ItemProvenance]]:
        """A canonical file as structured items, with its pins (on the ref) and provenance (viewer+)."""
        space, _ = self._require(space_id, user_id, user_email, "viewer")
        ref = self._find_ref(space_id, slug)
        if ref is None:
            raise MemoryEntryNotFoundError(f"entry '{slug}' not found in space '{space_id}'")
        if space.file_format != "canonical":
            raise MemoryValidationError("This space doesn't use the item format.", code="not_canonical")
        current = self._current_file(ref, slug)
        return ref, current.items, self.repository.get_provenance(space_id, slug)

    def replaced_items(
        self, space_id: str, user_id: str, user_email: Optional[str], slug: str
    ) -> Dict[str, List[ArchivedItem]]:
        """What each of a file's items replaced, while the archive still has it (viewer+; 2.6c's markers).

        ``{anchor: [archived items, oldest first]}``, from the ``ARCHIVE#`` rows
        whose ``supersededBy`` is that anchor: the items a merge folded into it,
        or an older item it superseded. Nothing new is stored, and nothing here
        reaches a model: it is for the file view only.
        """
        self._require(space_id, user_id, user_email, "viewer")
        now = _now_iso()
        out: Dict[str, List[ArchivedItem]] = {}
        for row in sorted(self.repository.list_archived_items(space_id), key=lambda a: a.archive_id):
            if row.slug == slug and row.superseded_by and row.restorable_until > now:
                out.setdefault(row.superseded_by, []).append(row)
        return out

    def set_pinned(
        self, space_id: str, user_id: str, user_email: Optional[str], slug: str, anchor: str, *, pinned: bool
    ) -> List[str]:
        """Pin or unpin one item (editor+). Returns the file's pinned anchors."""
        space, _ = self._require(space_id, user_id, user_email, "editor")
        if space.file_format != "canonical":
            raise MemoryValidationError("Only item-format files have pins.", code="not_canonical")
        anchor = (anchor or "").strip().lower()
        ref = self._find_ref(space_id, slug)
        if ref is None:
            raise MemoryEntryNotFoundError(f"entry '{slug}' not found in space '{space_id}'")
        if pinned and anchor not in {i.anchor for i in self._current_file(ref, slug).items}:
            raise MemoryEntryNotFoundError(f"'{slug}' has no item {anchor}")

        def apply(index: MemoryIndex) -> List[str]:
            fresh = next((e for e in index.entries if e.slug == slug), None)
            if fresh is None:
                raise MemoryEntryNotFoundError(f"entry '{slug}' not found in space '{space_id}'")
            if pinned and fresh.content_hash != ref.content_hash:
                raise MemorySpaceConcurrencyError(f"'{slug}' changed while pinning. Read it again and retry.")
            current = set(fresh.pinned)
            current = current | {anchor} if pinned else current - {anchor}
            fresh.pinned = sorted(current)
            return fresh.pinned

        result, _ = self._mutate_index(space_id, apply)
        return result

    def list_archived_items(self, space_id: str, user_id: str, user_email: Optional[str]) -> List[ArchivedItem]:
        """Restorable items, newest first (viewer+). Expired rows DynamoDB hasn't removed yet are left out."""
        self._require(space_id, user_id, user_email, "viewer")
        now = _now_iso()
        rows = [a for a in self.repository.list_archived_items(space_id) if a.restorable_until > now]
        return sorted(rows, key=lambda a: a.archive_id, reverse=True)

    def restore_archived_item(
        self, space_id: str, user_id: str, user_email: Optional[str], archive_id: str
    ) -> SaveResult:
        """Put an archived item back at the end of its file (editor+), keeping its anchor and provenance.

        A file deleted since is created again. The restore is an ordinary save
        (``reason: restore``), so it is validated, versioned and counted like
        any other; the archive row goes once it has committed.
        """
        space, _ = self._require(space_id, user_id, user_email, "editor")
        row = self.repository.get_archived_item(space_id, archive_id)
        if row is None or row.restorable_until <= _now_iso():
            raise MemorySpaceNotFoundError(f"archived item '{archive_id}' not found in space '{space_id}'")
        ref = self._find_ref(space_id, row.slug)
        current_items = self._current_file(ref, row.slug).items if ref is not None else ()
        # An anchor the file has since minted again comes back under a fresh one.
        taken = {i.anchor for i in current_items}
        anchor = row.anchor
        while anchor in taken:
            anchor = new_anchor()
        body = render_items([*current_items, Item(text=row.text, anchor=anchor)])
        result = self.save_entry(
            space_id, user_id, user_email, row.slug, body,
            reason="restore",
            restorable=[anchor],
            context=SaveContext(restored={anchor: row.provenance or ItemProvenance(added_by=row.archived_by)}),
        )
        try:
            self.repository.delete_archived_item(space_id, archive_id)
        except Exception:
            logger.warning("Could not clear restored archive row %s in %s", archive_id, space_id, exc_info=True)
        return result

    # ---- proposals (Shared Projects 2.5a) ---------------------------------

    def create_proposal(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        text: str,
        *,
        description: Optional[str] = None,
        aliases: Optional[List[str]] = None,
        proposer_kind: ProposerKind = "member",
        source_session_id: Optional[str] = None,
    ) -> Tuple[MemoryProposal, List[str]]:
        """Queue a change to a project's shared memory for an editor (viewer+).

        The text goes through the same checks as a save (§4.3 steps 1–5), so a
        proposal an editor can't approve is refused now, while the proposer can
        still fix it. What is stored is the proposer's text, not its render: an
        approval runs the pipeline again against the file as it is by then.
        Returns the proposal and the save's warnings.
        """
        space, _ = self._require(space_id, user_id, user_email, "viewer")
        if space.scope != "shared":
            raise MemoryValidationError(
                "Proposals are for a project's shared memory.", code="proposals_unsupported"
            )
        pending = [p for p in self.repository.list_proposals(space_id) if p.state == "pending"]
        if len(pending) >= max_pending_proposals():
            raise MemoryProposalStateError(
                f"This project already has {len(pending)} changes waiting for review. "
                "Ask an editor to review them before proposing more."
            )
        now = _now_iso()
        prepared = self._prepare_save(space, slug, text, description=description, aliases=aliases, now=now)
        base = prepared.current_ref
        proposal = MemoryProposal(
            proposal_id=_new_proposal_id(),
            slug=prepared.slug,
            text=text,
            description=description,
            aliases=aliases,
            base_version=base.version if base else 0,
            base_content_hash=base.content_hash if base else "",
            tokens=prepared.count.tokens,
            proposer_id=user_id,
            proposer_email=(user_email or "").strip().lower(),
            proposer_kind=proposer_kind,
            source_session_id=source_session_id,
            created_at=now,
        )
        self.repository.put_proposal(space_id, proposal)
        return proposal, list(prepared.warnings)

    def list_proposals(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        *,
        state: Optional[ProposalState] = None,
    ) -> List[MemoryProposal]:
        """Newest first. Editors see every proposal; anyone else sees their own."""
        _, role = self._require(space_id, user_id, user_email, "viewer")
        proposals = self.repository.list_proposals(space_id)
        if _ROLE_RANK[role] < _ROLE_RANK["editor"]:
            proposals = [p for p in proposals if p.proposer_id == user_id]
        if state is not None:
            proposals = [p for p in proposals if p.state == state]
        return sorted(proposals, key=lambda p: p.proposal_id, reverse=True)

    def get_proposal(
        self, space_id: str, user_id: str, user_email: Optional[str], proposal_id: str
    ) -> MemoryProposal:
        """One proposal, to an editor or its proposer. Anyone else gets not-found."""
        _, role = self._require(space_id, user_id, user_email, "viewer")
        proposal = self.repository.get_proposal(space_id, proposal_id)
        if proposal is None or (_ROLE_RANK[role] < _ROLE_RANK["editor"] and proposal.proposer_id != user_id):
            raise MemorySpaceNotFoundError(f"proposal '{proposal_id}' not found in space '{space_id}'")
        return proposal

    def proposal_is_stale(self, space_id: str, proposal: MemoryProposal) -> bool:
        """Whether the file changed (or appeared, or went) since the proposal was written."""
        current = self._find_ref(space_id, proposal.slug)
        return (current.content_hash if current else "") != proposal.base_content_hash

    def approve_proposal(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        proposal_id: str,
        *,
        text: Optional[str] = None,
        description: Optional[str] = None,
        note: Optional[str] = None,
        ops: Optional[Sequence[int]] = None,
    ) -> Tuple[MemoryProposal, SaveResult]:
        """Apply a pending proposal as a save (``reason: proposal``), editor+.

        ``text`` is the reviewer's edited version. Without one, a proposal whose
        file has changed since it was written is refused (409): applying it would
        silently undo the newer edit. The proposal is claimed (pending →
        approved) before the save, so two reviewers can't both apply it, and
        put back to pending if the save fails.

        A compaction proposal (2.6) without ``text`` applies its ``ops`` (all, or
        the indexes given) to the file as it is now; see :meth:`_approve_compaction`.
        """
        self._require(space_id, user_id, user_email, "editor")
        proposal = self.get_proposal(space_id, user_id, user_email, proposal_id)
        self._require_pending(proposal)
        if ops is not None and (proposal.kind != "compaction" or text is not None):
            raise MemoryValidationError(
                "Choosing changes is for maintenance proposals approved as proposed.", code="ops_unsupported"
            )
        if proposal.kind == "compaction" and text is None:
            return self._approve_compaction(space_id, user_id, user_email, proposal, ops=ops, note=note)
        if text is None and self.proposal_is_stale(space_id, proposal):
            raise MemorySpaceConcurrencyError(
                f"'{proposal.slug}' has changed since this was proposed. "
                "Review it against the current file and approve an edited version, or reject it."
            )
        decided = proposal.model_copy(update={
            "state": "approved",
            "decided_by": user_id,
            "decided_by_email": (user_email or "").strip().lower(),
            "decided_at": _now_iso(),
            "note": _clean_note(note),
            "edited": text is not None,
        })
        self._transition(space_id, decided, expected="pending")
        try:
            result = self.save_entry(
                space_id, user_id, user_email, proposal.slug, text if text is not None else proposal.text,
                description=description if description is not None else proposal.description,
                aliases=proposal.aliases,
                reason="proposal",
                proposal_id=proposal.proposal_id,
                context=SaveContext(
                    source_session_id=proposal.source_session_id,
                    proposal_id=proposal.proposal_id,
                    proposed_by=proposal.proposer_email or None,
                    approved_by=_normalize_email(user_email) or None,
                ),
            )
        except Exception:
            self._transition(space_id, proposal, expected="approved")
            raise
        decided.result_version = result.ref.version
        try:
            self.repository.put_proposal(space_id, decided)
        except Exception:
            logger.warning("Could not record the version proposal %s wrote", proposal_id, exc_info=True)
        return decided, result

    def reject_proposal(
        self, space_id: str, user_id: str, user_email: Optional[str], proposal_id: str, *, note: Optional[str] = None
    ) -> MemoryProposal:
        """Decline a pending proposal (editor+). Nothing is written to the file."""
        self._require(space_id, user_id, user_email, "editor")
        proposal = self.get_proposal(space_id, user_id, user_email, proposal_id)
        self._require_pending(proposal)
        decided = proposal.model_copy(update={
            "state": "rejected",
            "decided_by": user_id,
            "decided_by_email": (user_email or "").strip().lower(),
            "decided_at": _now_iso(),
            "note": _clean_note(note),
        })
        self._transition(space_id, decided, expected="pending")
        return decided

    def withdraw_proposal(
        self, space_id: str, user_id: str, user_email: Optional[str], proposal_id: str
    ) -> MemoryProposal:
        """The proposer takes back their own pending proposal."""
        self._require(space_id, user_id, user_email, "viewer")
        proposal = self.repository.get_proposal(space_id, proposal_id)
        if proposal is None or proposal.proposer_id != user_id:
            raise MemorySpaceNotFoundError(f"proposal '{proposal_id}' not found in space '{space_id}'")
        self._require_pending(proposal)
        withdrawn = proposal.model_copy(update={"state": "withdrawn", "decided_at": _now_iso()})
        self._transition(space_id, withdrawn, expected="pending")
        return withdrawn

    # ---- maintenance proposals (Shared Projects 2.6) ----------------------

    def create_compaction_proposal(
        self,
        space_id: str,
        *,
        requester_id: str,
        requester_email: str,
        slug: str,
        ops: List[MaintenanceOp],
        verification: MaintenanceVerification,
        run_id: str,
        base: MemoryEntryRef,
        items: Sequence[Item],
        new_files: Sequence[NewFile] = (),
    ) -> MemoryProposal:
        """Queue a maintenance run's changes to one file, in the name of the member who started it.

        Called by the maintenance worker, which holds no user session: the
        member's editor role was checked when they started the run. The result
        (``items``) is checked like any save first, and so is every file a split
        would create (``new_files``, 2.6c), so a reviewer is never shown a
        change that can't be applied. A file takes one maintenance proposal at
        a time, and the space's pending cap applies.
        """
        space = self.repository.get_space(space_id)
        if space is None:
            raise MemorySpaceNotFoundError(f"memory space '{space_id}' not found")
        pending = [p for p in self.repository.list_proposals(space_id) if p.state == "pending"]
        if any(p.kind == "compaction" and p.slug == slug for p in pending):
            raise MemoryProposalStateError(f"'{slug}' already has maintenance changes waiting for review.")
        if len(pending) >= max_pending_proposals():
            raise MemoryProposalStateError(f"This project already has {len(pending)} changes waiting for review.")
        body = render_items(items, allow_new=True)
        now = _now_iso()
        for new in new_files:
            if self._find_ref(space_id, new.slug) is not None:
                raise MemoryValidationError(f"A file named '{new.slug}' already exists.", code="name_collision")
            moved = [i.anchor for i in new.items if i.anchor]
            self._prepare_save(
                space, new.slug, render_items(new.items), description=new.description, aliases=None, now=now,
                restorable=moved, lint_skip=moved,
            )
        prepared = self._prepare_save(
            space, slug, body, description=None, aliases=None, now=now,
            extra_files=[_PendingFile(slug=new.slug) for new in new_files],
        )
        proposal = MemoryProposal(
            proposal_id=_new_proposal_id(),
            kind="compaction",
            slug=slug,
            text=body,
            base_version=base.version,
            base_content_hash=base.content_hash,
            tokens=prepared.count.tokens,
            proposer_id=requester_id,
            proposer_email=_normalize_email(requester_email),
            proposer_kind="maintenance",
            created_at=_now_iso(),
            ops=ops,
            verification=verification,
            run_id=run_id,
        )
        self.repository.put_proposal(space_id, proposal)
        return proposal

    def preview_compaction(
        self, space_id: str, proposal: MemoryProposal, *, selected: Optional[Sequence[int]] = None
    ) -> Tuple[CompactionResult, Optional[MemoryEntryRef]]:
        """A compaction proposal's ops applied to the file as it is now. Reads the file.

        A split whose new name has been taken since (by a file's name or alias)
        no longer applies.
        """
        entries = self.repository.get_index(space_id).entries
        ref = next((e for e in entries if e.slug == proposal.slug), None)
        if ref is None:
            ops = proposal.ops or []
            skipped = list(range(len(ops))) if selected is None else list(selected)
            return CompactionResult(items=(), skipped=skipped), None
        items = self._current_file(ref, proposal.slug).items
        return apply_ops(
            items, proposal.ops or [], pinned=ref.pinned, selected=selected, taken=build_name_table(entries)
        ), ref

    def compaction_view(self, space_id: str, proposal: MemoryProposal) -> Tuple[str, bool]:
        """``(text, stale)`` for a pending compaction proposal, as a reviewer should see it.

        While the file is unchanged that is the stored text. Once it has
        changed, the text is recomputed against the current file, and the
        proposal is stale only if none of its changes still apply.
        """
        if not self.proposal_is_stale(space_id, proposal):
            return proposal.text, False
        result, ref = self.preview_compaction(space_id, proposal)
        if ref is None or not result.applied:
            return proposal.text, True
        return render_items(result.items, allow_new=True), False

    def _approve_compaction(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        proposal: MemoryProposal,
        *,
        ops: Optional[Sequence[int]],
        note: Optional[str],
    ) -> Tuple[MemoryProposal, SaveResult]:
        """Apply the chosen ops to the file as it is now (``reason: maintenance``).

        Ops are addressed by anchor, so an edit since the run doesn't block the
        rest: an op whose items changed, went or got pinned is skipped, and
        ``applied_ops`` records what went in. None left to apply is a 409. A
        split creates its file (``created_files``), which joins ``MEMORY.md``
        under the shared index budget.
        """
        total = len(proposal.ops or [])
        if ops is not None and (not ops or any(i < 0 or i >= total for i in ops)):
            raise MemoryValidationError(
                f"Choose one or more changes, numbered 0 to {total - 1}.", code="ops_invalid"
            )
        result, ref = self.preview_compaction(space_id, proposal, selected=ops)
        if ref is None or not result.applied:
            raise MemorySpaceConcurrencyError(
                f"'{proposal.slug}' has changed since maintenance ran, and none of these changes still apply. "
                "Decline it, and run maintenance again if the file still needs it."
            )
        decided = proposal.model_copy(update={
            "state": "approved",
            "decided_by": user_id,
            "decided_by_email": _normalize_email(user_email),
            "decided_at": _now_iso(),
            "note": _clean_note(note),
            "applied_ops": result.applied,
        })
        from .hydration import PROJECT_MEMORY_MAX_TOKENS

        # approve_proposal required editor already.
        space = self.repository.get_space(space_id)
        if space is None:
            raise MemorySpaceNotFoundError(f"memory space '{space_id}' not found")
        self._transition(space_id, decided, expected="pending")
        try:
            saved = self._apply_compaction(
                space, user_id, user_email, proposal.slug, result,
                base_content_hash=ref.content_hash,
                index_budget=PROJECT_MEMORY_MAX_TOKENS,
                collect=True,
                proposal_id=proposal.proposal_id,
                run_id=proposal.run_id,
                context=SaveContext(
                    proposal_id=proposal.proposal_id,
                    proposed_by=proposal.proposer_email or None,
                    approved_by=_normalize_email(user_email) or None,
                ),
            )
        except Exception:
            self._transition(space_id, proposal, expected="approved")
            raise
        decided.result_version = saved.ref.version
        if saved.created:
            decided.created_files = [r.slug for r in saved.created]
        try:
            self.repository.put_proposal(space_id, decided)
        except Exception:
            logger.warning("Could not record the version proposal %s wrote", proposal.proposal_id, exc_info=True)
        return decided, saved

    @staticmethod
    def _require_pending(proposal: MemoryProposal) -> None:
        if proposal.state != "pending":
            raise MemoryProposalStateError(f"This proposal was already {proposal.state}.")

    def _transition(self, space_id: str, proposal: MemoryProposal, *, expected: str) -> None:
        try:
            self.repository.put_proposal(space_id, proposal, expected_state=expected)
        except OptimisticLockError as exc:
            raise MemoryProposalStateError("Someone else decided this proposal first.") from exc

    # ---- version history ------------------------------------------------

    def list_file_versions(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
    ) -> List[FileVersion]:
        """A file's saved versions, newest first (viewer+)."""
        self._require(space_id, user_id, user_email, "viewer")
        versions = self.repository.list_file_versions(space_id, slug)
        if not versions and self._find_ref(space_id, slug) is None:
            raise MemorySpaceNotFoundError(f"entry '{slug}' not found in space '{space_id}'")
        return sorted(versions, key=lambda v: v.version, reverse=True)

    def read_file_version(
        self,
        space_id: str,
        user_id: str,
        user_email: Optional[str],
        slug: str,
        version: int,
    ) -> Tuple[FileVersion, str]:
        """One saved version of a file and its text (viewer+)."""
        self._require(space_id, user_id, user_email, "viewer")
        row = self.repository.get_file_version(space_id, slug, version)
        if row is None:
            raise MemorySpaceNotFoundError(f"version {version} of '{slug}' not found in space '{space_id}'")
        text = self.store.get(content_key(space_id, row.content_hash)).decode("utf-8")
        return row, text

    # ---- helpers -------------------------------------------------------

    def _mutate_index(
        self, space_id: str, apply: Callable[[MemoryIndex], "_T"]
    ) -> Tuple["_T", MemoryIndex]:
        """Read-modify-conditional-write the manifest with bounded retry.

        ``apply(index)`` mutates ``index.entries`` in place and returns any
        value the caller needs afterward (e.g. the replaced refs to GC). The
        helper bumps the version and persists conditionally on the version it
        read; on a concurrent change it re-reads and re-applies, converging
        because entry writes touch a single slug. Exhausting the retries raises
        :class:`MemorySpaceConcurrencyError`. Returns ``(apply_result, final_index)``.
        """
        for attempt in range(_MAX_MANIFEST_RETRIES):
            index = self.repository.get_index(space_id)
            expected = index.version
            result = apply(index)  # may raise (e.g. NotFound) — propagate as-is
            index.version = expected + 1
            try:
                self.repository.put_index(index, expected_version=expected)
            except ManifestTooLargeError as exc:
                raise MemoryValidationError(
                    "This space has too many files for one manifest. Remove or merge some files first.",
                    code="manifest_too_large",
                ) from exc
            except OptimisticLockError:
                if attempt + 1 >= _MAX_MANIFEST_RETRIES:
                    raise MemorySpaceConcurrencyError(
                        f"memory space '{space_id}' is being edited concurrently; "
                        "retry the write"
                    )
                continue
            return result, index
        # Unreachable: the loop either returns or raises above.
        raise MemorySpaceConcurrencyError(space_id)

    def _find_ref(self, space_id: str, slug: str) -> Optional[MemoryEntryRef]:
        for ref in self.repository.get_index(space_id).entries:
            if ref.slug == slug:
                return ref
        return None

    def _key_in_use(
        self,
        space_id: str,
        s3_key: str,
        *,
        index: Optional[MemoryIndex] = None,
    ) -> bool:
        """True if an entry, a file version or the space index references ``s3_key``.

        Objects are content-addressed, so identical content under different
        slugs shares one object — never delete a key another ref still points
        at.
        """
        return s3_key in self._referenced_keys(space_id, index=index)

    def _referenced_keys(
        self,
        space_id: str,
        *,
        index: Optional[MemoryIndex] = None,
        space: Optional[MemorySpace] = None,
    ) -> set[str]:
        """Every object key the space still needs: entries, versions, index."""
        idx = index if index is not None else self.repository.get_index(space_id)
        keys = {e.s3_key for e in idx.entries}
        keys.update(
            content_key(space_id, v.content_hash) for v in self.repository.list_file_versions(space_id)
        )
        current = space if space is not None else self.repository.get_space(space_id)
        if current is not None and current.index_s3_key:
            keys.add(current.index_s3_key)
        return keys

    def _current_file(self, ref: MemoryEntryRef, slug: str) -> CurrentFile:
        """Parse the stored version of a canonical file."""
        parsed = parse_file(self.store.get(ref.s3_key).decode("utf-8"))
        return CurrentFile(
            frontmatter=frontmatter_from_parsed(parsed.frontmatter or {}, name=slug),
            items=parsed.items,
        )

    def _record_version(self, space_id: str, version: FileVersion) -> None:
        """Write a ``FILEVER`` row after its commit; a failure loses history, not content."""
        try:
            self.repository.put_file_version(space_id, version)
        except Exception:  # noqa: BLE001 - the save itself already committed
            logger.warning(
                "memory-spaces: could not record version %d of slug in space=%s",
                version.version,
                space_id,
                exc_info=True,
            )

    @staticmethod
    def _encode(text: str) -> bytes:
        try:
            return text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise MemoryValidationError(
                "The text contains characters that cannot be stored (invalid Unicode).",
                code="invalid_text",
            ) from exc

    def _touch(self, space_id: str) -> None:
        space = self.repository.get_space(space_id)
        if space is not None:
            space.updated_at = _now_iso()
            self.repository.put_space(space)


def turn_path_memory_service() -> MemorySpaceService:
    """A service for the chat turn's memory load, on the process-cached DynamoDB resource.

    A bare ``MemorySpaceService()`` builds its own ``boto3.resource("dynamodb")``, so
    every turn that loaded memory opened a new connection pool and paid a fresh TLS
    handshake before its ``GetItem``: about 115 ms on dev for a warm personal
    assistant turn, most of which the turn waited for. Sharing the resource the rest
    of the turn path uses (``apis.shared.aws_clients``, which tests reset per test)
    keeps that connection warm. Building the service is a ``Table`` handle, so it is
    not cached itself. Callers that keep a repository on a thread of their own (the
    stats writer, the maintenance runner) still build their own.
    """
    from apis.shared.aws_clients import get_resource

    return MemorySpaceService(repository=MemorySpaceRepository(dynamodb=get_resource("dynamodb")))
