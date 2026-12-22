"""Request/response models for the Memory Spaces user surface (A2).

The SPA consumes camelCase; FastAPI serializes by alias, so responses declare
camelCase aliases with ``populate_by_name`` for snake_case construction —
matching the assistants/schedules API models.

Who last changed a file is stored as a user id, and answered as an email
(``updatedBy``) and a display name (``updatedByName``), the way the Projects
API identifies people: internal user ids do not leave the API. A space that
belongs to a project has no ``ownerId`` either; its owner is the project's.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field

from apis.shared.directory import DirectoryPerson
from apis.shared.memory.lint import LintFinding
from apis.shared.memory.models import (
    EntryType,
    FileFormat,
    MemoryScope,
    FileVersion,
    MemoryEntryRef,
    MemorySpace,
    Role,
    ShareRole,
    SpaceMember,
)
from apis.shared.memory.service import ConsolidationReport, SaveResult
from apis.shared.memory.templates import TEMPLATES, SpaceTemplate


# ---- requests ----------------------------------------------------------


class CreateSpaceRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)
    template: str = Field("blank")
    file_format: FileFormat = Field(
        "freeform",
        alias="fileFormat",
        description="canonical = item lists checked on every save; fixed for the life of the space",
    )


class UpsertEntryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    body: str = Field(..., description="The entry's markdown content")
    entry_type: EntryType = Field("fact", alias="type")
    description: str = Field("")
    indexed: Dict[str, Any] = Field(default_factory=dict)
    aliases: Optional[List[str]] = Field(
        None, description="Other names [[links]] may use (canonical spaces only); omit to keep"
    )


class UpdateIndexRequest(BaseModel):
    content: str = Field(..., description="The MEMORY.md index text")


class ShareRequest(BaseModel):
    email: str = Field(..., min_length=1, description="Grantee email")
    permission: ShareRole = Field("viewer", description="viewer | editor")


class UpdateShareRequest(BaseModel):
    permission: ShareRole = Field(..., description="viewer | editor")


# ---- responses ---------------------------------------------------------


class TemplateResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    template_id: str = Field(..., alias="templateId")
    name: str
    description: str

    @classmethod
    def from_template(cls, t: SpaceTemplate) -> "TemplateResponse":
        return cls(template_id=t.template_id, name=t.name, description=t.description)


def visible_owner_id(space: MemorySpace) -> Optional[str]:
    """A project's space is shown without its owner's user id: project members see people by email."""
    return None if space.project_id else space.owner_id


def _updated_by(user_id: str, people: Mapping[str, DirectoryPerson]) -> Dict[str, Any]:
    """``updated_by``/``updated_by_name`` for a stored user id: an email and a name, or blank if unknown."""
    person = people.get(user_id) if user_id else None
    return {"updated_by": person.email if person else "", "updated_by_name": (person.name or None) if person else None}


class SpaceSummaryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    space_id: str = Field(..., alias="spaceId")
    name: str
    template: str
    role: Role
    owner_id: Optional[str] = Field(None, alias="ownerId", description="Null for a project's space")
    created_at: str = Field("", alias="createdAt")
    updated_at: str = Field("", alias="updatedAt")
    file_format: FileFormat = Field("freeform", alias="fileFormat")
    scope: MemoryScope = "personal"
    project_id: Optional[str] = Field(None, alias="projectId")
    #: Set on a personal assistant's space, which can't be shared or deleted on its own.
    assistant_id: Optional[str] = Field(None, alias="assistantId")

    @classmethod
    def from_space(cls, space: MemorySpace, role: Role) -> "SpaceSummaryResponse":
        return cls(
            space_id=space.space_id,
            name=space.name,
            template=space.template,
            role=role,
            owner_id=visible_owner_id(space),
            created_at=space.created_at,
            updated_at=space.updated_at,
            file_format=space.file_format,
            scope=space.scope,
            project_id=space.project_id,
            assistant_id=space.assistant_id,
        )


class SpacesListResponse(BaseModel):
    spaces: List[SpaceSummaryResponse]
    templates: List[TemplateResponse] = Field(default_factory=list)


class EntryRefResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    slug: str
    entry_type: EntryType = Field("fact", alias="type")
    description: str = ""
    size: int = 0
    updated: str = ""
    updated_by: str = Field("", alias="updatedBy", description="Email of who last saved it; empty if unknown")
    updated_by_name: Optional[str] = Field(None, alias="updatedByName")
    indexed: Dict[str, Any] = Field(default_factory=dict)
    aliases: List[str] = Field(default_factory=list)
    tokens: Optional[int] = None
    tokens_method: Optional[str] = Field(None, alias="tokensMethod")
    item_count: Optional[int] = Field(None, alias="itemCount")
    archived: bool = False
    version: int = 0

    @classmethod
    def from_ref(cls, r: MemoryEntryRef, people: Mapping[str, DirectoryPerson]) -> "EntryRefResponse":
        """``people``: who the stored user ids are, by user id (the routes' ``_people``)."""
        return cls(
            slug=r.slug,
            entry_type=r.entry_type,
            description=r.description,
            size=r.size,
            updated=r.updated,
            **_updated_by(r.updated_by, people),
            indexed=r.indexed,
            aliases=list(r.aliases),
            tokens=r.tokens,
            tokens_method=r.tokens_method,
            item_count=r.item_count,
            archived=r.archived,
            version=r.version,
        )


class SaveEntryResponse(EntryRefResponse):
    """A saved entry plus what the save pipeline wants the caller to know."""

    warnings: List[str] = Field(default_factory=list)
    minted_anchors: List[str] = Field(default_factory=list, alias="mintedAnchors")
    removed_anchors: List[str] = Field(default_factory=list, alias="removedAnchors")
    archived_links: List[str] = Field(default_factory=list, alias="archivedLinks")
    over_soft_threshold: bool = Field(False, alias="overSoftThreshold")

    @classmethod
    def from_result(cls, result: SaveResult, people: Mapping[str, DirectoryPerson]) -> "SaveEntryResponse":
        base = EntryRefResponse.from_ref(result.ref, people).model_dump()
        return cls(
            **base,
            warnings=result.warnings,
            minted_anchors=result.minted_anchors,
            removed_anchors=result.removed_anchors,
            archived_links=result.archived_links,
            over_soft_threshold=result.over_soft_threshold,
        )


class FileVersionResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    version: int
    content_hash: str = Field(..., alias="contentHash")
    size: int = 0
    tokens: Optional[int] = None
    tokens_method: Optional[str] = Field(None, alias="tokensMethod")
    updated_by: str = Field("", alias="updatedBy", description="Email of who saved it; empty if unknown")
    updated_by_name: Optional[str] = Field(None, alias="updatedByName")
    updated_at: str = Field("", alias="updatedAt")
    reason: str = "edit"

    @classmethod
    def from_version(cls, v: FileVersion, people: Mapping[str, DirectoryPerson]) -> "FileVersionResponse":
        return cls(
            version=v.version,
            content_hash=v.content_hash,
            size=v.size,
            tokens=v.tokens,
            tokens_method=v.tokens_method,
            **_updated_by(v.updated_by, people),
            updated_at=v.updated_at,
            reason=v.reason,
        )


class FileHistoryResponse(BaseModel):
    slug: str
    versions: List[FileVersionResponse]


class FileVersionContentResponse(FileVersionResponse):
    slug: str
    content: str


class SpaceDetailResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    space_id: str = Field(..., alias="spaceId")
    name: str
    template: str
    role: Role
    owner_id: Optional[str] = Field(None, alias="ownerId", description="Null for a project's space")
    created_at: str = Field("", alias="createdAt")
    updated_at: str = Field("", alias="updatedAt")
    file_format: FileFormat = Field("freeform", alias="fileFormat")
    scope: MemoryScope = "personal"
    project_id: Optional[str] = Field(None, alias="projectId")
    assistant_id: Optional[str] = Field(None, alias="assistantId")
    index: str = Field("", description="The MEMORY.md index text")
    entries: List[EntryRefResponse] = Field(default_factory=list)


class LintFindingResponse(BaseModel):
    """One thing the content check found (2.7). ``message`` is the sentence to show; never stored."""

    model_config = ConfigDict(populate_by_name=True)

    rule: str
    category: str = Field(..., description="instruction | markup | secret | sensitive")
    where: str = Field(..., description="item | description | index")
    position: Optional[int] = Field(None, description="1-based item number, or index line number")
    anchor: Optional[str] = None
    label: Optional[str] = None
    excerpt: Optional[str] = Field(None, description="The matched words; never given for a credential or a deployment pattern")
    message: str = Field(..., description="The sentence, with where: \"Item 2 reads like …\"")
    summary: str = Field(..., description="The sentence without where, for showing beside the item: \"Reads like …\"")

    @classmethod
    def of(cls, finding: LintFinding) -> "LintFindingResponse":
        return cls(**finding.to_dict())


class EntryContentResponse(BaseModel):
    slug: str
    content: str
    lint: List[LintFindingResponse] = Field(
        default_factory=list,
        description="A personal assistant's space only: what the content check finds in the file as it stands",
    )


class IndexContentResponse(BaseModel):
    content: str


class EntriesListResponse(BaseModel):
    entries: List[EntryRefResponse]


class MemberResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    email: str
    permission: ShareRole = "viewer"
    created_at: str = Field("", alias="createdAt")

    @classmethod
    def from_member(cls, m: SpaceMember) -> "MemberResponse":
        return cls(email=m.email, permission=m.permission, created_at=m.created_at)


class MembersListResponse(BaseModel):
    members: List[MemberResponse]


class ConsolidateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    apply_gc: bool = Field(True, alias="applyGc")
    strip_dead_links: bool = Field(False, alias="stripDeadLinks")


class ConsolidationReportResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    space_id: str = Field(..., alias="spaceId")
    entry_count: int = Field(..., alias="entryCount")
    index_cap: int = Field(..., alias="indexCap")
    over_cap: bool = Field(..., alias="overCap")
    orphans_deleted: int = Field(0, alias="orphansDeleted")
    duplicate_groups: List[List[str]] = Field(default_factory=list, alias="duplicateGroups")
    dead_links: List[str] = Field(default_factory=list, alias="deadLinks")
    stripped_dead_links: bool = Field(False, alias="strippedDeadLinks")

    @classmethod
    def from_report(cls, r: "ConsolidationReport") -> "ConsolidationReportResponse":
        return cls(
            space_id=r.space_id,
            entry_count=r.entry_count,
            index_cap=r.index_cap,
            over_cap=r.over_cap,
            orphans_deleted=r.orphans_deleted,
            duplicate_groups=r.duplicate_groups,
            dead_links=r.dead_links,
            stripped_dead_links=r.stripped_dead_links,
        )


def all_templates() -> List[TemplateResponse]:
    return [TemplateResponse.from_template(t) for t in TEMPLATES.values()]
