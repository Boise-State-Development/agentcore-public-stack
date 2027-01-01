"""Models for personal-assistant blueprints (docs/specs/personal-assistants.md §3).

A **blueprint** is what an admin writes once and assigns to roles: the locked
instructions, the model, the memory template, the tool rules and the default
schedules every user's assistant starts from. PA.1 stores blueprints and their
role assignments; the per-user copy (``kind: "personal"``) is PA.2.

Storage, in the existing agent-templates table under a prefix of its own:

    PK = BLUEPRINT#{blueprintId}   SK = METADATA      name, status, latestVersion, roles, draft
    PK = BLUEPRINT#{blueprintId}   SK = VERSION#{n}   one immutable published version

The **draft** lives on ``METADATA``: an admin edits it freely, and *publishing*
copies it into the next ``VERSION#``. Versions are never rewritten, so a copy
that follows version ``n`` can always read exactly what ``n`` said.

``roles`` on ``METADATA`` is a **display projection** of the assignment items on
the app-roles table (``assignment.py``), written in the same transaction. The
role items are what resolution reads, as CLAUDE.md's RBAC rule requires of every
role-side record. An assignment is not a permission (§3.2).

Wire shape is camelCase, matching the newer admin surfaces.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from apis.shared.assistants.models import MAX_AGENT_INSTRUCTIONS_CHARS
from apis.shared.scheduled_prompts.models import ActiveHours, IntervalUnit, ScheduleCadence

from .materialize import COPIES_ATTRIBUTE_PREFIX, MAX_ABOUT_USER_CHARS, MAX_SOURCES, canonical_ref

BLUEPRINT_PK_PREFIX = "BLUEPRINT#"
METADATA_SK = "METADATA"
VERSION_SK_PREFIX = "VERSION#"

#: ``bp-`` and twelve hex characters: safe in a URL, a DynamoDB key and a log line.
BLUEPRINT_ID_RE = re.compile(r"^bp-[a-f0-9]{12}$")

MAX_NAME_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 500
MAX_EMOJI_LENGTH = 16
MAX_ABOUT_PROMPT_LENGTH = 300
#: Same cap as a watch schedule's own ``standingInstructions`` (proactive-trust.md §3.1).
MAX_STANDING_INSTRUCTIONS_LENGTH = 2_000
#: Same cap as a schedule's ``promptText``.
MAX_PROMPT_TEXT_LENGTH = 20_000
MAX_TOOLS_PER_LIST = 50
MAX_SCHEDULES = 4
#: Same cap as a schedule's ``actWithoutAsking``.
MAX_ACT_WITHOUT_ASKING = 20
MAX_TOOL_ID_LENGTH = 200

BlueprintStatus = Literal["draft", "published"]
BlueprintScheduleRole = Literal["brief", "watch"]

DEFAULT_MEMORY_TEMPLATE = "chief-of-staff"


class _Camel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


def _clean_ids(values: List[str]) -> List[str]:
    """Trim, drop blanks and duplicates, keep the admin's order.

    Scoped refs are canonicalized (``"gmail:: send"`` is ``gmail::send``, ``"gmail::"`` is
    ``gmail``), as the binding resolver reads them, so the forbidden rule sees what binds.
    """
    seen: Dict[str, None] = {}
    for raw in values:
        value = canonical_ref(raw)
        if not value:
            continue
        if len(value) > MAX_TOOL_ID_LENGTH:
            raise ValueError(f"Tool id is longer than {MAX_TOOL_ID_LENGTH} characters")
        seen.setdefault(value, None)
    return list(seen)


class BlueprintTools(_Camel):
    """Catalog tool ids (scoped refs ``toolId::mcpToolName`` allowed), §3.1.

    ``required`` is the floor for the assistant's own behaviour, not a grant: a
    required tool the user's role doesn't grant is dropped with notice (§5.3).
    """

    required: List[str] = Field(default_factory=list, max_length=MAX_TOOLS_PER_LIST)
    recommended: List[str] = Field(default_factory=list, max_length=MAX_TOOLS_PER_LIST)
    forbidden: List[str] = Field(default_factory=list, max_length=MAX_TOOLS_PER_LIST)

    @field_validator("required", "recommended", "forbidden")
    @classmethod
    def _dedupe(cls, values: List[str]) -> List[str]:
        return _clean_ids(values)


#: The most loop sources a blueprint names: one per source tool, at most the tool lists' cap.
MAX_LOOP_SOURCES = 20


class LoopSource(_Camel):
    """One source tool that can carry an open loop, and the read call that checks one (§6.4).

    ``source`` is the catalog id a loop's ``ref.source`` names (the Runtime's stamp of the call
    an item was found with, OL.2); ``readTool`` is that source's read call, the scoped ref
    ``source::toolName`` of an MCP server's tool or the source itself for a built-in. The
    blueprint check requires it to be read-only (``checks.check_loop_sources``), and a copy
    that connects the source binds it as a required tool (``materialize.loop_read_tools``).
    """

    source: str = Field(..., min_length=1, max_length=MAX_TOOL_ID_LENGTH)
    read_tool: str = Field(..., min_length=1, max_length=MAX_TOOL_ID_LENGTH)

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        value = canonical_ref(value)
        if not value or "::" in value:
            raise ValueError("A loop source is a catalog tool id, without a ::tool part")
        return value

    @field_validator("read_tool")
    @classmethod
    def _read_tool(cls, value: str) -> str:
        value = canonical_ref(value)
        if not value:
            raise ValueError("Name the read call that checks a loop")
        return value

    @model_validator(mode="after")
    def _same_source(self) -> "LoopSource":
        if self.read_tool.split("::", 1)[0] != self.source:
            raise ValueError(f"{self.read_tool} isn't a tool of {self.source}")
        return self


#: A blueprint schedule's id: ``s-`` and eight hex characters.
SCHEDULE_ID_RE = r"^s-[a-f0-9]{8}$"


def new_schedule_id() -> str:
    import uuid

    return f"s-{uuid.uuid4().hex[:8]}"


class BlueprintSchedule(_Camel):
    """One default schedule (§3.1). Every one is a watch schedule that posts to the thread.

    ``id`` names the schedule across drafts and versions (PA.5, §7): a user's copy of it
    follows the schedule with the same id in a later version, wherever it sits in the
    list, and stops following when the id is gone. It is assigned when a draft is saved
    without one and kept by every later save.
    """

    id: Optional[str] = Field(None, pattern=SCHEDULE_ID_RE)
    role: BlueprintScheduleRole
    prompt_text: str = Field(..., min_length=1, max_length=MAX_PROMPT_TEXT_LENGTH)
    cadence: ScheduleCadence
    hour_local: Optional[int] = Field(None, ge=0, le=23)
    #: 0 = Monday … 6 = Sunday, for a weekly cadence; a copy's schedule runs on Monday without one.
    weekday: Optional[int] = Field(None, ge=0, le=6)
    interval_value: Optional[int] = Field(None, ge=1)
    interval_unit: Optional[IntervalUnit] = None
    #: The local hours an interval schedule may run (``activeHours``), read in the user's time zone.
    active_hours: Optional[ActiveHours] = None
    include_held: bool = False
    max_cost_per_day: Optional[Decimal] = Field(None, gt=0, le=100)
    act_without_asking: List[str] = Field(default_factory=list, max_length=MAX_ACT_WITHOUT_ASKING)

    @field_validator("act_without_asking")
    @classmethod
    def _act_entries(cls, values: List[str]) -> List[str]:
        cleaned = _clean_ids(values)
        for entry in cleaned:
            # ``{catalogId}/{toolName}``, as a schedule's own list (proactive-trust.md §7.5).
            catalog_id, _, tool_name = entry.partition("/")
            if not catalog_id or not tool_name:
                raise ValueError("actWithoutAsking entries are '{catalogId}/{toolName}'")
        return cleaned

    @model_validator(mode="after")
    def _cadence_fields(self) -> "BlueprintSchedule":
        from apis.shared.scheduled_prompts.budget import requires_budget
        from apis.shared.scheduled_prompts.service import MIN_INTERVAL_MINUTES, interval_to_minutes

        if self.cadence == "interval":
            if self.interval_value is None or self.interval_unit is None:
                raise ValueError("An interval schedule needs intervalValue and intervalUnit")
            minutes = interval_to_minutes(self.interval_value, self.interval_unit)
            if minutes < MIN_INTERVAL_MINUTES:
                raise ValueError(f"An interval schedule runs at most every {MIN_INTERVAL_MINUTES} minutes")
            if requires_budget(self.cadence, minutes) and self.max_cost_per_day is None:
                raise ValueError("A schedule under 60 minutes needs maxCostPerDay")
        else:
            if self.hour_local is None:
                raise ValueError("A daily, weekday or weekly schedule needs hourLocal")
            if self.active_hours is not None:
                raise ValueError("Only an interval schedule has a run window (activeHours)")
            self.interval_value = None
            self.interval_unit = None
        if self.cadence != "weekly":
            self.weekday = None
        if self.include_held and self.role != "brief":
            raise ValueError("Only the brief schedule can include held items")
        return self


class BlueprintContent(_Camel):
    """The fields of a draft and of a published version (§3.1).

    Everything is optional enough to save a half-written draft; ``checks.py``
    decides what a *publish* needs (a model, instructions, a catalog row).
    """

    name: str = Field(..., min_length=1, max_length=MAX_NAME_LENGTH)
    emoji: str = Field("", max_length=MAX_EMOJI_LENGTH)
    description: str = Field("", max_length=MAX_DESCRIPTION_LENGTH)
    instructions: str = Field("", max_length=MAX_AGENT_INSTRUCTIONS_CHARS)
    about_prompt: str = Field("", max_length=MAX_ABOUT_PROMPT_LENGTH)
    model_id: Optional[str] = Field(None, max_length=200)
    memory_template: str = Field(DEFAULT_MEMORY_TEMPLATE, max_length=64)
    tools: BlueprintTools = Field(default_factory=BlueprintTools)
    #: For each source tool that can carry an open loop, the read call that checks one (PA.6b).
    loop_sources: List[LoopSource] = Field(default_factory=list, max_length=MAX_LOOP_SOURCES)
    schedules: List[BlueprintSchedule] = Field(default_factory=list, max_length=MAX_SCHEDULES)
    standing_instructions: str = Field("", max_length=MAX_STANDING_INSTRUCTIONS_LENGTH)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        return value

    @field_validator("model_id")
    @classmethod
    def _blank_model(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        return value or None

    @model_validator(mode="after")
    def _one_brief(self) -> "BlueprintContent":
        if sum(1 for s in self.schedules if s.role == "brief") > 1:
            raise ValueError("A blueprint has at most one brief schedule")
        ids = [s.id for s in self.schedules if s.id]
        if len(ids) != len(set(ids)):
            raise ValueError("Each schedule in a blueprint needs its own id")
        loop_ids = [ls.source for ls in self.loop_sources]
        if len(loop_ids) != len(set(loop_ids)):
            raise ValueError("Each loop source names its read call once")
        return self

    def with_schedule_ids(self, previous: Optional["BlueprintContent"] = None) -> "BlueprintContent":
        """This content with an id on every schedule, keeping the ones it has (PA.5, §7).

        A schedule sent without one, from a client that never had ids, takes the id of
        ``previous``'s schedule in the same place with the same role, so re-saving the
        same content keeps its schedules' identity (and stays a no-op). Anything else is new.
        """
        if all(s.id for s in self.schedules):
            return self
        taken = {s.id for s in self.schedules if s.id}
        before = previous.schedules if previous is not None else []
        schedules = []
        for i, s in enumerate(self.schedules):
            if not s.id:
                old = before[i] if i < len(before) else None
                inherit = old is not None and old.id and old.role == s.role and old.id not in taken
                s = s.model_copy(update={"id": old.id if inherit else new_schedule_id()})
                taken.add(s.id)
            schedules.append(s)
        return self.model_copy(update={"schedules": schedules})

    def to_item(self) -> Dict[str, Any]:
        """The DynamoDB map: camelCase, ``Decimal`` amounts, no ``None`` values."""
        return self.model_dump(by_alias=True, exclude_none=True, mode="python")

    def canonical(self) -> Dict[str, Any]:
        """JSON-safe form used to compare a draft with the last published version."""
        return self.model_dump(by_alias=True, exclude_none=True, mode="json")


class BlueprintCreate(BlueprintContent):
    """``POST /admin/personal-assistants``: the first draft."""


class BlueprintDraftUpdate(BlueprintContent):
    """``PUT /admin/personal-assistants/{id}``: the whole draft, replaced."""


class BlueprintRolesUpdate(_Camel):
    """``PUT /admin/personal-assistants/{id}/roles``: the whole list, replaced."""

    role_ids: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("role_ids")
    @classmethod
    def _dedupe(cls, values: List[str]) -> List[str]:
        return _clean_ids(values)


class Blueprint(_Camel):
    """The ``METADATA`` item: the live pointer plus the draft."""

    blueprint_id: str
    name: str
    emoji: str = ""
    status: BlueprintStatus = "draft"
    latest_version: int = 0
    roles: List[str] = Field(default_factory=list)
    draft: BlueprintContent
    created_at: str
    created_by: Optional[str] = None
    updated_at: str
    updated_by: Optional[str] = None
    published_at: Optional[str] = None
    published_by: Optional[str] = None
    #: Copies on each version, keyed by the version number as a string (PA.2, §3.3).
    copies: Dict[str, int] = Field(default_factory=dict)

    @property
    def copy_count(self) -> int:
        return sum(max(n, 0) for n in self.copies.values())

    @classmethod
    def from_item(cls, item: Dict[str, Any]) -> "Blueprint":
        return cls(
            blueprint_id=str(item["PK"])[len(BLUEPRINT_PK_PREFIX):],
            name=item.get("name", ""),
            emoji=item.get("emoji", ""),
            status=item.get("status", "draft"),
            latest_version=int(item.get("latestVersion", 0)),
            roles=sorted(item.get("roles") or []),
            draft=BlueprintContent.model_validate(item.get("draft") or {"name": item.get("name", "")}),
            created_at=item["createdAt"],
            created_by=item.get("createdBy"),
            updated_at=item["updatedAt"],
            updated_by=item.get("updatedBy"),
            published_at=item.get("publishedAt"),
            published_by=item.get("publishedBy"),
            copies=_copy_counts(item),
        )


def _copy_counts(item: Dict[str, Any]) -> Dict[str, int]:
    """``copiesV{n}`` attributes on ``METADATA``, the counts adoption and setup keep (§4.3)."""
    counts: Dict[str, int] = {}
    for key, value in item.items():
        if key.startswith(COPIES_ATTRIBUTE_PREFIX):
            suffix = key[len(COPIES_ATTRIBUTE_PREFIX):]
            if suffix.isdigit() and int(value or 0) > 0:
                counts[str(int(suffix))] = int(value)
    return counts


class BlueprintVersion(_Camel):
    """One ``VERSION#{n}`` item: immutable once written."""

    blueprint_id: str
    version: int
    content: BlueprintContent
    published_at: str
    published_by: Optional[str] = None
    published_by_email: Optional[str] = None

    @classmethod
    def from_item(cls, item: Dict[str, Any]) -> "BlueprintVersion":
        return cls(
            blueprint_id=str(item["PK"])[len(BLUEPRINT_PK_PREFIX):],
            version=int(item["version"]),
            content=BlueprintContent.model_validate(item["content"]),
            published_at=item["publishedAt"],
            published_by=item.get("publishedBy"),
            published_by_email=item.get("publishedByEmail"),
        )


class BlueprintVersionSummary(_Camel):
    version: int
    name: str
    model_id: Optional[str] = None
    published_at: str
    published_by_email: Optional[str] = None
    #: Users' assistants on this version now (PA.2).
    copies: int = 0


class BlueprintIssue(_Camel):
    """One finding from ``checks.check_blueprint``.

    ``blocking`` findings refuse a publish. The rest are warnings the page
    shows, such as an assigned role that doesn't grant the model: an admin may
    fix the role after publishing, and a turn degrades with notice anyway.
    """

    code: str
    field: str
    message: str
    blocking: bool = True


class RoleAssignmentView(_Camel):
    """How one role resolves, for the page (§3.2)."""

    role_id: str
    role_label: str
    priority: int
    #: The blueprint this role's members are offered when it is their top role.
    offered_blueprint_id: Optional[str] = None
    #: Blueprints assigned to this role that its members are *not* offered.
    shadowed_blueprint_ids: List[str] = Field(default_factory=list)


class BlueprintDetail(_Camel):
    """``GET/PUT /admin/personal-assistants/{id}``."""

    blueprint: Blueprint
    issues: List[BlueprintIssue] = Field(default_factory=list)
    has_unpublished_changes: bool = False
    versions: List[BlueprintVersionSummary] = Field(default_factory=list)
    assignments: List[RoleAssignmentView] = Field(default_factory=list)
    #: What publishing the draft would cost the copies (PA.2, §3.3).
    publish_preview: Optional["PublishPreview"] = None


class BlueprintListResponse(_Camel):
    blueprints: List[Blueprint]
    #: Every role with at least one assignment, and what it resolves to.
    assignments: List[RoleAssignmentView] = Field(default_factory=list)


# ── the copy (PA.2, §4) ─────────────────────────────────────────────────────


def _clean_sources(values: Optional[List[str]]) -> Optional[List[str]]:
    if values is None:
        return None
    return _clean_ids(values)


class BriefChoice(_Camel):
    """When the user wants the morning brief (§4.4): an hour of the day in their time zone."""

    hour_local: int = Field(..., ge=0, le=23)


class AssistantSetupRequest(_Camel):
    """``POST /assistant`` (§4.4).

    ``timezone`` (IANA) is what every schedule the setup creates runs in, and is required
    when the blueprint has schedules. ``brief`` replaces the blueprint's hour for its brief.
    """

    blueprint_id: str = Field(..., max_length=64)
    name: Optional[str] = Field(None, max_length=MAX_NAME_LENGTH)
    about_user: str = Field("", max_length=MAX_ABOUT_USER_CHARS)
    sources: List[str] = Field(default_factory=list, max_length=MAX_SOURCES)
    brief: Optional[BriefChoice] = None
    timezone: Optional[str] = Field(None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: Optional[str]) -> Optional[str]:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        value = (value or "").strip()
        if not value:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown time zone: {value}")
        return value

    @field_validator("sources")
    @classmethod
    def _sources(cls, values: List[str]) -> List[str]:
        return _clean_ids(values)

    @field_validator("name")
    @classmethod
    def _name(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        return value or None


class AssistantUpdateRequest(_Camel):
    """``PATCH /assistant``: only the fields sent change (§4.4)."""

    name: Optional[str] = Field(None, max_length=MAX_NAME_LENGTH)
    about_user: Optional[str] = Field(None, max_length=MAX_ABOUT_USER_CHARS)
    sources: Optional[List[str]] = Field(None, max_length=MAX_SOURCES)
    #: Go ahead with a sources change that stops binding a source open loops depend on.
    #: Without it such a change is refused (409, ``code: "open_loops"``) so the client can
    #: warn first (§6.4).
    confirm_open_loops: bool = False

    @field_validator("sources")
    @classmethod
    def _sources(cls, values: Optional[List[str]]) -> Optional[List[str]]:
        return _clean_sources(values)

    @field_validator("name")
    @classmethod
    def _name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name can't be blank")
        return value


class AdoptionNotice(_Camel):
    """Shown once by ``GET /assistant`` after the copy adopted a new version (§4.3)."""

    from_version: int
    to_version: int
    removed_sources: List[str] = Field(default_factory=list)
    at: Optional[str] = None


class SourceSignIn(_Camel):
    """One OAuth connector a copy's tools need, and the tools it serves."""

    provider_id: str
    tool_ids: List[str] = Field(default_factory=list)


class AssistantAccess(_Camel):
    """What of the blueprint the caller can't use (§3.2: an assignment is not a permission).

    A turn drops these with notice (§5.3): an unavailable model falls through to the
    user's default, an unavailable required tool is left out.
    """

    model_available: bool = True
    unavailable_tools: List[str] = Field(default_factory=list)
    #: The connectors the copy's tools need a sign-in for (§4.4, §8), each with the tools
    #: it serves, in binding order. Whether the user has signed in is the client's read
    #: of ``GET /connectors/{providerId}/status``, which needs its callback header.
    sign_ins: List[SourceSignIn] = Field(default_factory=list)


class PersonalAssistantView(_Camel):
    """The caller's copy, as ``/assistant`` returns it. Never its materialized instructions."""

    assistant_id: str
    blueprint_id: str
    blueprint_version: int
    name: str
    emoji: str = ""
    description: str = ""
    about_user: str = ""
    #: The question the copy's blueprint version asks about the user (§8.1), so a settings
    #: screen asks it as setup did. With a copy the state carries no ``offer`` to read it from.
    about_prompt: str = ""
    sources: List[str] = Field(default_factory=list)
    required_tools: List[str] = Field(default_factory=list)
    model_id: Optional[str] = None
    #: The assistant's Memory Space (§6.1), for the settings page's link to it; absent
    #: while Memory Spaces are off.
    personal_space_id: Optional[str] = None
    created_at: str
    updated_at: str


class BlueprintScheduleSummary(_Camel):
    """One of a blueprint version's schedules, as a client shows it (§7, §8).

    On the offer it says what setup will make (the brief's ``hourLocal`` is the default the
    setup screen starts from); on a copy's state, ``missingSchedules`` lists the ones the copy
    doesn't have, which ``POST /assistant/schedules`` adds back. No prompt text: that is the
    admin's, and the schedule screen shows the user's own copy of it once one exists.
    """

    id: Optional[str] = None
    role: str
    label: str
    cadence: str
    hour_local: Optional[int] = None
    weekday: Optional[int] = None
    interval_value: Optional[int] = None
    interval_unit: Optional[str] = None
    active_hours: Optional[Dict[str, str]] = None


class AssistantOffer(_Camel):
    """The blueprint the caller is offered by the one-assistant rule (§3.2), for setup."""

    blueprint_id: str
    version: int
    name: str
    emoji: str = ""
    description: str = ""
    about_prompt: str = ""
    model_id: Optional[str] = None
    required_tools: List[str] = Field(default_factory=list)
    recommended_tools: List[str] = Field(default_factory=list)
    forbidden_tools: List[str] = Field(default_factory=list)
    #: What setup will make, while scheduled runs can make them (empty otherwise).
    schedules: List[BlueprintScheduleSummary] = Field(default_factory=list)


class AssistantScheduleView(_Camel):
    """One of the copy's schedules (§7), as ``/assistant`` lists them. Edited on ``/schedules``."""

    schedule_id: str
    label: str
    #: ``brief`` or ``watch`` for a schedule setup made; ``None`` for one the user added.
    role: Optional[str] = None
    cadence: str
    hour_local: Optional[int] = None
    interval_value: Optional[int] = None
    interval_unit: Optional[str] = None
    timezone: str
    state: str
    next_run_at: Optional[str] = None
    #: The user has edited the prompt or standing instructions, so a new version leaves them.
    customized: bool = False
    #: A new version can still change it; ``False`` once the blueprint dropped this schedule.
    follows_blueprint: bool = False


class SourceServerTool(_Camel):
    """One tool of an MCP server on the Sources screen (§5.2), pickable by its scoped ref."""

    name: str
    ref: str
    description: str = ""
    required: bool = False
    recommended: bool = False
    selected: bool = False


class SourceOption(_Camel):
    """One catalog tool the caller's role grants, as the Sources screen lists it (§5.2).

    ``required`` is ticked and locked, ``recommended`` pre-ticked at setup, ``selected``
    is in the copy's sources. ``wholeServer`` is false when the blueprint forbids one of
    the server's tools: the server can then only be picked tool by tool, and the
    forbidden tools are left out of ``serverTools``.
    """

    tool_id: str
    display_name: str
    description: str = ""
    category: str = ""
    requires_oauth_provider: Optional[str] = None
    required: bool = False
    recommended: bool = False
    selected: bool = False
    whole_server: bool = True
    server_tools: List[SourceServerTool] = Field(default_factory=list)


class AssistantSourcesResponse(_Camel):
    """``GET /assistant/sources``: what the caller may choose from, for setup or settings."""

    blueprint_id: str
    version: int
    sources: List[SourceOption] = Field(default_factory=list)
    #: Required tools the caller's role doesn't grant: a turn runs without them (§5.3).
    unavailable_required: List[str] = Field(default_factory=list)


class AssistantStateResponse(_Camel):
    """``GET/POST/PATCH /assistant``: the copy, or the offer when there is none."""

    assistant: Optional[PersonalAssistantView] = None
    offer: Optional[AssistantOffer] = None
    notice: Optional[AdoptionNotice] = None
    access: Optional[AssistantAccess] = None
    schedules: List[AssistantScheduleView] = Field(default_factory=list)
    #: Whether the user can be acted for while away (a headless grant), for a copy that has
    #: schedules. ``False`` means they exist but won't run until scheduled runs are turned
    #: on; ``None`` means no schedules, or that it couldn't be read.
    scheduled_runs_enabled: Optional[bool] = None
    #: The copy's version's schedules the copy has none of (§7): a copy made before PA.5 or
    #: while scheduled runs were off, or one whose user deleted a schedule. Adoption never
    #: makes them; ``POST /assistant/schedules`` adds one back. Empty while scheduled runs
    #: can't make them.
    missing_schedules: List[BlueprintScheduleSummary] = Field(default_factory=list)


class AddScheduleRequest(_Camel):
    """``POST /assistant/schedules``: add back one of the blueprint's schedules (§7)."""

    blueprint_schedule_id: str = Field(..., max_length=32)
    timezone: str = Field(..., max_length=64)
    #: Replaces the blueprint's hour for a brief with a time of day.
    hour_local: Optional[int] = Field(None, ge=0, le=23)

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        value = (value or "").strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown time zone: {value}")
        return value


class StartThreadRequest(_Camel):
    """``POST /assistant/thread``: open the assistant's thread, starting it if there is none (§8.2)."""

    #: The caller's zone, for a copy with no schedule to take one from.
    timezone: Optional[str] = Field(None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: Optional[str]) -> Optional[str]:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        value = (value or "").strip()
        if not value:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown time zone: {value}")
        return value


class AssistantThreadResponse(_Camel):
    """The assistant's thread: where to open it."""

    assistant_id: str
    session_id: str
    #: Whether this request started it.
    created: bool = False


class PublishPreview(_Camel):
    """What publishing the draft costs every copy (§3.3, §9): one cache write each.

    An estimate: the instructions' tokens at four characters a token, at the model's
    cache-write rate (1.25x its input rate when the row names none). The real rewrite
    also re-writes what follows the system prompt in each conversation, so it is a floor.
    """

    copies: int = 0
    instruction_tokens: int = 0
    model_id: Optional[str] = None
    cache_write_usd_per_million: Optional[float] = None
    estimated_usd: Optional[float] = None


BlueprintDetail.model_rebuild()
