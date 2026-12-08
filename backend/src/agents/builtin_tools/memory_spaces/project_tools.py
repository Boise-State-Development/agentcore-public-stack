"""Scope-addressed Memory-Space tools for a project's harness (Shared Projects 2.4b).

A project's harness Agent reaches two spaces by scope instead of by binding:
``project`` is the project's shared space and ``mine`` is the invoking member's
``personal_in_project`` space. The tools close over one :class:`ProjectMemoryScopes`
(the project id, the two space ids and the member), so they can only address that
project's spaces as that member. ``MemorySpaceService`` re-checks the member's role
on every call, from the project (``resolve_permission`` is project-aware since 2.4a),
so a member removed or demoted mid-session gets an error result on the next call.

Ordinary Agents keep the binding-addressed ``memory_list/read/write`` in
:mod:`.tools`, byte for byte: a harness never gets those, and no ordinary Agent gets
these. The agent cache key carries a digest of the ids closed over here
(``memory_binding_digest`` on the project shape).

A member's own space is created by their first ``memory_save(scope="mine")``, not
when the turn starts (2.4a): three writes before the first token of every member's
first turn would cost more than they buy.

A save that creates a file also adds it to that scope's ``MEMORY.md``, the only part
of a space injected into a task. Left to the model, the index line was usually
forgotten, so teammates' assistants never saw the file (the 2026-10 team simulation, G2).

``memory_read`` counts each file it returns in that file's ``STATS#`` row (2.6b),
once per turn and off the tool's return path (``apis/shared/memory/stats.py``).

``memory_save`` also says when to save to "mine" and to make a preference's description
the rule itself (G17): asked to "remember this just for me", Haiku 4.5 kept it in the
conversation and never saved it, and a saved preference whose index line only named it
("My status-check reply format") was not read in the next task.

An update keeps the index in step (the 2026-10-15 QA pass): ``description`` is required,
and a save that changes it rewrites the file's own index line in place. Before, an update
left the line naming the old value, and the next conversation answered it 3 of 3 times.

A save is conditional on the version this conversation read (B6). ``memory_read`` records
the content hash it returned, per conversation and member; ``memory_save`` sends it as the
save's base, so a teammate's save in between is a conflict rather than lost, and a file
this conversation never read can't be replaced blind.

``memory_save(replaces=...)`` renames a file (2026-10-16). With no way to rename, a model
asked to "update the team name" saved the file's items under a new name, leaving the old
file in place, and told the member it had renamed it. A save to a new name that carries
another file's anchors now says which file they came from and how to rename it.

The specs state the description's length limit (2026-11-27). ``memory_save`` asked for
"the rule itself" as the description and never said it is capped, so a model wrote the
whole rule and was refused: in production that one refusal was 24 of the 41 failed saves
whose result length was recorded over 28 days, each one a file re-sent in full.

They ask for about 100 characters, not the limit itself. Told "at most 160", a model aimed
at 160 and could not count that exactly: on dev one save went 178, 168, 168, then 156, and
most descriptions landed within 20 characters of the limit.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Literal, Optional, Tuple

from strands import ToolContext, tool

from apis.shared.auth.models import User
from apis.shared.memory.format import MAX_DESCRIPTION_CHARS
from apis.shared.memory.hydration import MINE_MEMORY_MAX_TOKENS, PROJECT_MEMORY_MAX_TOKENS
from apis.shared.memory.service import (
    NEW_FILE,
    MemoryEntryNotFoundError,
    MemorySpaceConcurrencyError,
    MemorySpaceError,
    MemorySpaceNotFoundError,
    MemorySpacePermissionError,
    MemorySpaceService,
    MemoryValidationError,
    SaveContext,
)
from apis.shared.memory.stats import record_read
from apis.shared.memory.store import compute_content_hash
from apis.shared.projects.service import ProjectConflictError, ProjectError, ProjectNotFoundError
from apis.shared.scheduled_prompts.models import is_headless_session

logger = logging.getLogger(__name__)

Scope = Literal["project", "mine"]
SCOPES = ("project", "mine")
_LABELS = {"project": "project memory", "mine": "your memory in this project"}
# Each scope's index is injected under its own budget; a line past it would be cut off.
_INDEX_BUDGETS = {"project": PROJECT_MEMORY_MAX_TOKENS, "mine": MINE_MEMORY_MAX_TOKENS}
_INDEX_SLUG = "MEMORY.md"
_ARCHIVED = "This project is archived, so its memory is read-only."
_NOT_A_MEMBER = "You are no longer a member of this project, so its memory is unavailable."
_UNATTENDED_INDEX = (
    "This is a scheduled run, so it can't change the project's MEMORY.md index. "
    "Use memory_propose for the file instead; an editor adds it to the index on approval."
)
_UNATTENDED_RENAME = (
    "This is a scheduled run, so it can't rename project files. Leave the file as it is "
    "and say in your answer which file should be renamed, and to what."
)
# How many of the files a conversation read the unknown-anchor hint looks through.
_ANCHOR_HINT_FILES = 5
_ANCHOR_IN_TEXT_RE = re.compile(r"<!--\s*e:([0-9A-Za-z]{8})\s*-->")


def _session_of(tool_context: Optional[ToolContext]) -> Optional[str]:
    """The task this call runs in, for item provenance (2.5a-2), or None.

    Read at call time from the agent's session manager (``config.session_id``),
    as the context ledger does, so the tools stay memoized per member rather
    than per session.
    """
    manager = getattr(getattr(tool_context, "agent", None), "_session_manager", None)
    session_id = getattr(getattr(manager, "config", None), "session_id", None)
    return session_id if isinstance(session_id, str) and session_id else None


def _is_index_slug(slug: str) -> bool:
    return slug.strip().lower() == _INDEX_SLUG.lower()


# What each conversation last read of each file: the base its next save of that file
# is checked against (B6). Keyed by conversation and member, never the conversation
# alone (CLAUDE.md: a session id does not name a conversation), and held in the
# process rather than on an agent, since one conversation can be served by more than
# one. Runtime affinity keeps a conversation's turns on one container; a turn that
# lands elsewhere finds no base and is asked to read the file again.
_READ_BASES: "OrderedDict[Tuple[str, str, str, str], str]" = OrderedDict()
_READ_BASES_MAX = 4096
_READ_BASES_LOCK = threading.Lock()


def _base_key(session_id: Optional[str], user_id: str, space_id: str, slug: str) -> Tuple[str, str, str, str]:
    return (session_id or "", user_id or "", space_id, slug.strip().casefold())


def _remember_base(key: Tuple[str, str, str, str], content_hash: str) -> None:
    with _READ_BASES_LOCK:
        _READ_BASES[key] = content_hash
        _READ_BASES.move_to_end(key)
        while len(_READ_BASES) > _READ_BASES_MAX:
            _READ_BASES.popitem(last=False)


def _read_base(key: Tuple[str, str, str, str]) -> Optional[str]:
    with _READ_BASES_LOCK:
        return _READ_BASES.get(key)


def _forget_base(key: Tuple[str, str, str, str]) -> None:
    with _READ_BASES_LOCK:
        _READ_BASES.pop(key, None)


# The MEMORY.md text each conversation last read or saved, and the files whose index
# line its own saves wrote, so an index save that conflicts only with those lines can
# rebase onto them. Same keying, process scope and loss on a container move as
# ``_READ_BASES``: a turn that lands elsewhere just gets the conflict, as before.
#
# Why: a model that saves a file and MEMORY.md in one batch (or the file, then the
# index) conflicted with the line the file's own save had just added, and was told
# "someone else saved it". On dev that was 26 of 45 refused saves (2026-10-01 to
# 2026-11-13): two saves in one call, exactly one refused, then a re-read.
_INDEX_TEXTS: "OrderedDict[Tuple[str, str, str], str]" = OrderedDict()
_OWN_LINES: "OrderedDict[Tuple[str, str, str], set]" = OrderedDict()
_INDEX_STATE_MAX = 1024
_LINK_LINE = re.compile(r"^\s*[-*]\s+\[\[\s*([^\[\]]+?)\s*\]\]")


def _space_key(session_id: Optional[str], user_id: str, space_id: str) -> Tuple[str, str, str]:
    return (session_id or "", user_id or "", space_id)


def _bounded_put(store: "OrderedDict[Any, Any]", key: Any, value: Any) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > _INDEX_STATE_MAX:
        store.popitem(last=False)


def _remember_index_text(key: Tuple[str, str, str], text: str) -> None:
    with _READ_BASES_LOCK:
        _bounded_put(_INDEX_TEXTS, key, text)


def _remember_own_line(key: Tuple[str, str, str], *slugs: Optional[str]) -> None:
    """Note that this conversation's save may write ``slugs``' index lines. Called before the save."""
    with _READ_BASES_LOCK:
        own = set(_OWN_LINES.get(key, set()))
        own.update(s.strip().casefold() for s in slugs if s)
        _bounded_put(_OWN_LINES, key, own)


# File saves in flight per conversation, member and scope. An index save in the same
# tool batch waits for them: run first, its new link to the file being saved would be
# refused as a link to nothing; run after, it conflicts only with that file's own line,
# which ``_rebased_index`` settles. Polled rather than awaited on a loop-bound primitive,
# since the count is process-wide.
_FILE_SAVES_IN_FLIGHT: dict = {}
_FILE_SAVE_WAIT_SECONDS = 15.0
_FILE_SAVE_POLL_SECONDS = 0.05


def _begin_save(
    tool_context: Optional[ToolContext], scopes: ProjectMemoryScopes, scope: str, slug: str
) -> Optional[Tuple[str, str, str]]:
    """Count a file save as in flight (synchronously, before any await); None for an index save."""
    if _is_index_slug(slug):
        return None
    key = (_session_of(tool_context) or "", scopes.user.user_id or "", scope)
    with _READ_BASES_LOCK:
        _FILE_SAVES_IN_FLIGHT[key] = _FILE_SAVES_IN_FLIGHT.get(key, 0) + 1
    return key


def _end_save(key: Optional[Tuple[str, str, str]]) -> None:
    if key is None:
        return
    with _READ_BASES_LOCK:
        left = _FILE_SAVES_IN_FLIGHT.get(key, 0) - 1
        if left > 0:
            _FILE_SAVES_IN_FLIGHT[key] = left
        else:
            _FILE_SAVES_IN_FLIGHT.pop(key, None)


async def _await_file_saves(tool_context: Optional[ToolContext], scopes: ProjectMemoryScopes, scope: str) -> None:
    key = (_session_of(tool_context) or "", scopes.user.user_id or "", scope)
    # One yield first, so a file save started in the same batch has registered.
    await asyncio.sleep(0)
    waited = 0.0
    while waited < _FILE_SAVE_WAIT_SECONDS:
        with _READ_BASES_LOCK:
            if not _FILE_SAVES_IN_FLIGHT.get(key):
                return
        await asyncio.sleep(_FILE_SAVE_POLL_SECONDS)
        waited += _FILE_SAVE_POLL_SECONDS


def _rebased_index(key: Tuple[str, str, str], current: str, text: str, template: Optional[str]) -> Optional[str]:
    """``text`` rebased onto ``current``, or None unless every change since the read is our own line.

    The index this conversation read is diffed against the current one by line. Each
    added and each removed line must link a file this conversation saved; the one other
    change allowed is the blank starter's placeholder prose, which the first indexed file
    takes out. Any other change (a teammate's line, an edit on the Memory tab) is still a
    conflict. The lines our saves added that ``text`` does not link are kept, so the
    files stay in the index the model is replacing.
    """
    from collections import Counter

    from apis.shared.memory.service import _without_starter

    with _READ_BASES_LOCK:
        base = _INDEX_TEXTS.get(key)
        own = set(_OWN_LINES.get(key, set()))
    if base is None or not own:
        return None

    def linked(line: str) -> Optional[str]:
        match = _LINK_LINE.match(line)
        return match.group(1).casefold() if match else None

    def changes(before: str) -> tuple[list[str], list[str]]:
        old, new = Counter(before.split("\n")), Counter(current.split("\n"))
        return list((new - old).elements()), list((old - new).elements())

    added, removed = changes(base)
    if template and any(line.strip() and linked(line) is None for line in removed):
        added, removed = changes(_without_starter(base, template))
    if not any(line.strip() for line in added):
        return None
    if any(line.strip() and linked(line) not in own for line in added + removed):
        return None
    in_text = {slug for slug in map(linked, text.split("\n")) if slug}
    keep = [line for line in added if line.strip() and linked(line) not in in_text]
    if not keep:
        return text
    return text.rstrip("\n") + "\n" + "\n".join(keep) + "\n"


def _read_slugs(session_id: Optional[str], user_id: str, space_id: str) -> list[str]:
    """The files this conversation read in a space, most recent first (the index left out)."""
    with _READ_BASES_LOCK:
        keys = list(_READ_BASES)
    session, user = session_id or "", user_id or ""
    return [
        k[3] for k in reversed(keys)
        if k[0] == session and k[1] == user and k[2] == space_id and not _is_index_slug(k[3])
    ]


async def _anchor_hint(
    service: MemorySpaceService, space_id: str, session_id: Optional[str], user: User, slug: str, text: str
) -> str:
    """For a new file carrying another file's anchors: name that file, and how to rename it.

    The 2026-10-16 failure: asked to rename ``team/bsu_devs``, the model sent its
    items, anchors and all, to a new name; told only to drop the anchors, it made a
    second file and said it had renamed the first. Error path only, so the reads
    here cost a save that works nothing.
    """
    given = {a.lower() for a in _ANCHOR_IN_TEXT_RE.findall(text or "")}
    if not given:
        return ""
    for other in _read_slugs(session_id, user.user_id, space_id)[:_ANCHOR_HINT_FILES]:
        if other == slug.strip().casefold():
            continue
        try:
            body = await asyncio.to_thread(lambda: service.read_entry(space_id, user.user_id, user.email, other))
        except MemorySpaceError:
            continue
        if given & {a.lower() for a in _ANCHOR_IN_TEXT_RE.findall(body)}:
            return (
                f' Those anchors are from "{other}", which you read. To rename it, save again with '
                f'replaces="{other}" and keep them; to start a separate file, remove them.'
            )
    return ""


def _error(text: str) -> dict[str, Any]:
    return {"content": [{"text": f"❌ {text}"}], "status": "error"}


def _refused(exc: MemoryValidationError) -> str:
    """A validation refusal's text, with what to send instead where the message alone doesn't say."""
    if exc.code == "description_too_long":
        return (
            f"{exc} Send the same call again with `description` cut to one line of "
            f"{MAX_DESCRIPTION_CHARS} characters or fewer; the detail belongs in the file's items."
        )
    return str(exc)


def _bad_scope(scope: str) -> Optional[dict[str, Any]]:
    if scope in SCOPES:
        return None
    return _error(f'Unknown scope "{scope}". Use "project" or "mine".')


@dataclass
class ProjectMemoryScopes:
    """What the harness tools close over: one project, its two spaces, one member.

    ``personal_space_id`` is learned lazily. A member without a space yet gets
    one on their first save; the pointer never changes after that (it goes
    only when the project is purged), so a cached agent may keep the id.
    """

    project_id: str
    shared_space_id: Optional[str]
    personal_space_id: Optional[str]
    user: User

    @classmethod
    def for_member(
        cls, project_id: str, shared_space_id: Optional[str], personal_space_id: Optional[str], user: User
    ) -> "ProjectMemoryScopes":
        # A copy without the bearer token: the tools may outlive this request
        # in the agent cache and never need it.
        member = User(email=user.email, user_id=user.user_id, name=user.name, roles=list(user.roles or []))
        return cls(project_id, shared_space_id, personal_space_id, member)

    def space_id(self, scope: str) -> Optional[str]:
        """The space behind ``scope``, or None if it does not exist (yet). Sync."""
        if scope == "project":
            return self.shared_space_id
        if self.personal_space_id is None and self.user.user_id:
            from apis.shared.projects.repository import ProjectRepository

            self.personal_space_id = ProjectRepository().get_personal_space_id(self.project_id, self.user.user_id)
        return self.personal_space_id

    def ensure_personal_space(self) -> str:
        """The member's space, created through the project on first use. Sync.

        ``ProjectService`` settles a race between two first saves: the pointer
        write is conditional, and the loser deletes the space it made.
        """
        if self.space_id("mine"):
            return self.personal_space_id  # type: ignore[return-value]
        from apis.shared.projects.service import ProjectService

        self.personal_space_id = ProjectService().get_or_create_personal_space(self.project_id, self.user)
        return self.personal_space_id

    def project_is_archived(self) -> bool:
        from apis.shared.projects.repository import ProjectRepository

        project = ProjectRepository().get_project(self.project_id)
        return project is not None and project.status == "archived"

    # What the shared tool bodies say and budget per scope. A personal assistant's
    # scopes (``personal_tools.PersonalMemoryScopes``) answer these in its own words.

    def label(self, scope: str) -> str:
        return _LABELS[scope]

    def index_budget(self, scope: str) -> int:
        return _INDEX_BUDGETS[scope]

    def missing(self, scope: str) -> str:
        return _missing(scope)

    @property
    def unavailable(self) -> str:
        return _NOT_A_MEMBER

    @property
    def edit_place(self) -> str:
        """Where the member can delete or rename a file by hand."""
        return "the project's Memory tab"

    def unattended_index_refusal(self, scope: str) -> Optional[str]:
        """Why a scheduled run can't rewrite this scope's MEMORY.md; ``None`` when it can.

        The project scope's own rule (proposals) runs separately in the save.
        """
        return None


def _missing(scope: str) -> str:
    if scope == "project":
        return "This project has no shared memory yet."
    return "You have not saved anything to your own memory in this project yet."


def make_project_memory_list_tool(scopes: ProjectMemoryScopes):
    @tool
    async def memory_list(scope: Scope) -> dict[str, Any]:
        """List the files in project memory, without their content.

        `scope` is "project" (shared with every member of this project) or "mine"
        (your own notes in this project; only you can see them). Returns each file's
        name, description, last update and approximate size in tokens. The MEMORY.md
        index is not listed; read it with `memory_read`.

        Args:
            scope: "project" or "mine".
        """
        if (bad := _bad_scope(scope)) is not None:
            return bad
        return await _list_files(scopes, scope)

    return memory_list


async def _list_files(scopes: Any, scope: str) -> dict[str, Any]:
    """``memory_list``'s body, for either tool family."""
    try:
        space_id = await asyncio.to_thread(scopes.space_id, scope)
        if space_id is None:
            return {"content": [{"json": {"files": [], "note": scopes.missing(scope)}}], "status": "success"}
        entries = await asyncio.to_thread(
            MemorySpaceService().list_entries, space_id, scopes.user.user_id, scopes.user.email
        )
    except (MemorySpacePermissionError, MemorySpaceNotFoundError):
        return _error(scopes.unavailable)
    except MemorySpaceError as exc:
        return _error(f"Could not list {scopes.label(scope)}: {exc}")
    return {"content": [{"json": {"files": [_summary(e) for e in entries]}}], "status": "success"}


def _summary(entry: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"slug": entry.slug, "description": entry.description, "updated": entry.updated}
    if getattr(entry, "tokens", None) is not None:
        row["tokens"] = entry.tokens
    if getattr(entry, "aliases", None):
        row["aliases"] = list(entry.aliases)
    return row


# Where a turn keeps the files it has already counted (Strands builds a fresh
# ``invocation_state`` per invocation, so this is one turn's set).
_STATS_SEEN_KEY = "memory_stats_seen"


def _turn_reads(tool_context: Optional[ToolContext]) -> Optional[set]:
    state = getattr(tool_context, "invocation_state", None)
    if not isinstance(state, dict):
        return None
    seen = state.get(_STATS_SEEN_KEY)
    if not isinstance(seen, set):
        seen = state[_STATS_SEEN_KEY] = set()
    return seen


def make_project_memory_read_tool(scopes: ProjectMemoryScopes):
    @tool(context=True)
    async def memory_read(scope: Scope, slug: str, tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
        """Read one memory file in full.

        Items end with `<!-- e:… -->` anchors. Keep each anchor on its item when you
        save an edited file.

        Args:
            scope: "project" or "mine".
            slug: A file name from `memory_list` or a `[[link]]`, or "MEMORY.md" for the index.
        """
        if (bad := _bad_scope(scope)) is not None:
            return bad
        return await _read_file(scopes, scope, slug, tool_context)

    return memory_read


async def _read_file(scopes: Any, scope: str, slug: str, tool_context: Optional[ToolContext]) -> dict[str, Any]:
    """``memory_read``'s body, for either tool family."""
    user = scopes.user
    try:
        space_id = await asyncio.to_thread(scopes.space_id, scope)
        if space_id is None:
            return _error(scopes.missing(scope))
        service = MemorySpaceService()
        if _is_index_slug(slug):
            body = await asyncio.to_thread(service.read_index, space_id, user.user_id, user.email)
            _remember_index_text(_space_key(_session_of(tool_context), user.user_id, space_id), body)
        else:
            body = await asyncio.to_thread(service.read_entry, space_id, user.user_id, user.email, slug)
            # Off the return path: hands one UpdateItem to a background thread (2.6b).
            record_read(space_id, slug, seen=_turn_reads(tool_context))
        # The stored bytes are this text's UTF-8, so this is the version's content hash.
        _remember_base(
            _base_key(_session_of(tool_context), user.user_id, space_id, slug),
            compute_content_hash(body.encode("utf-8")),
        )
    except MemoryEntryNotFoundError:
        # Read as missing: a save of it now creates it, and is refused if someone else does first.
        _remember_base(_base_key(_session_of(tool_context), user.user_id, space_id, slug), NEW_FILE)
        return _error(f"There is no file '{slug}' in {scopes.label(scope)}.")
    except (MemorySpacePermissionError, MemorySpaceNotFoundError):
        return _error(scopes.unavailable)
    except MemorySpaceError as exc:
        return _error(f"Could not read '{slug}': {exc}")
    return {"content": [{"text": body}], "status": "success"}


_QUERY_KEYS = ("text", "updated_after")


def make_project_memory_query_tool(scopes: ProjectMemoryScopes):
    @tool
    async def memory_query(scope: Scope, where: dict[str, str]) -> dict[str, Any]:
        """Find memory files by name, description or date, without reading them.

        Args:
            scope: "project" or "mine".
            where: Filters, each optional: "text" matches a file's name, description
                or aliases (case-insensitive); "updated_after" is an ISO date such as
                "2026-09-01".
        """
        if (bad := _bad_scope(scope)) is not None:
            return bad
        return await _query_files(scopes, scope, where)

    return memory_query


async def _query_files(scopes: Any, scope: str, where: Optional[dict]) -> dict[str, Any]:
    """``memory_query``'s body, for either tool family."""
    unknown = sorted(set(where or {}) - set(_QUERY_KEYS))
    if unknown:
        return _error(f"Unknown filter {', '.join(unknown)}. Use \"text\" and/or \"updated_after\".")
    needle = str((where or {}).get("text") or "").strip().casefold()
    after = str((where or {}).get("updated_after") or "").strip()
    try:
        space_id = await asyncio.to_thread(scopes.space_id, scope)
        if space_id is None:
            return {"content": [{"json": {"files": [], "note": scopes.missing(scope)}}], "status": "success"}
        entries = await asyncio.to_thread(
            MemorySpaceService().list_entries, space_id, scopes.user.user_id, scopes.user.email
        )
    except (MemorySpacePermissionError, MemorySpaceNotFoundError):
        return _error(scopes.unavailable)
    except MemorySpaceError as exc:
        return _error(f"Could not search {scopes.label(scope)}: {exc}")

    def matches(entry: Any) -> bool:
        if after and (entry.updated or "") <= after:
            return False
        if needle:
            haystack = [entry.slug, entry.description or "", *(getattr(entry, "aliases", None) or [])]
            return any(needle in field.casefold() for field in haystack)
        return True

    files = [_summary(e) for e in entries if matches(e)]
    return {"content": [{"json": {"files": files}}], "status": "success"}


async def _save_file(
    scopes: ProjectMemoryScopes,
    scope: str,
    slug: str,
    text: str,
    description: str,
    replaces: str,
    tool_context: Optional[ToolContext],
) -> dict[str, Any]:
    """``memory_save``'s body; the tool wraps it so an index save can wait for the batch's file saves."""
    if (bad := _bad_scope(scope)) is not None:
        return bad
    user = scopes.user
    label = scopes.label(scope)
    session_id = _session_of(tool_context)
    renaming = (replaces or "").strip()
    if renaming and (_is_index_slug(slug) or _is_index_slug(renaming)):
        return _error("MEMORY.md can't be renamed, and no file can take its name.")
    if _is_index_slug(slug) and is_headless_session(session_id):
        refusal = scopes.unattended_index_refusal(scope)
        if refusal is not None:
            return _error(refusal)
    if scope == "project" and is_headless_session(session_id):
        # Nobody is watching a scheduled run, so what it would add to the
        # project's shared memory waits for an editor (shared-projects §9.3).
        if _is_index_slug(slug):
            return _error(_UNATTENDED_INDEX)
        if renaming:
            return _error(_UNATTENDED_RENAME)
        return await _propose(scopes, slug, text, description, session_id, unattended=True)
    key: Optional[Tuple[str, str, str, str]] = None
    old_key: Optional[Tuple[str, str, str, str]] = None
    base: Optional[str] = None
    service: Optional[MemorySpaceService] = None
    try:
        if scope == "mine":
            space_id = await asyncio.to_thread(scopes.ensure_personal_space)
        else:
            space_id = await asyncio.to_thread(scopes.space_id, scope)
            if space_id is None:
                return _error(f'{scopes.missing(scope)} Save it to "mine" instead.')
        key = _base_key(session_id, user.user_id, space_id, slug)
        base = _read_base(key)
        if renaming:
            # A rename moves the file this conversation read, so that read is the base.
            old_key = _base_key(session_id, user.user_id, space_id, renaming)
            base = _read_base(old_key)
            if base is None:
                return _error(
                    f'Not saved: memory_read "{renaming}" first, then save it as "{slug}" with '
                    f'replaces="{renaming}", keeping its anchors.'
                )
        service = MemorySpaceService()
        if _is_index_slug(slug):
            if base is None:
                return _error(f"Not saved: memory_read MEMORY.md of {label} first, then send back the whole index.")
            index_key = _space_key(session_id, user.user_id, space_id)
            rebased = False
            try:
                saved = await asyncio.to_thread(
                    lambda: service.save_index(space_id, user.user_id, user.email, text, base_content_hash=base)
                )
            except MemorySpaceConcurrencyError:
                saved = await _save_index_over_own_lines(service, space_id, scopes, index_key, text)
                if saved is None:
                    raise
                text, saved = saved
                rebased = True
            _remember_base(key, saved.space.index_content_hash)
            _remember_index_text(index_key, text)
            out = f"Updated the MEMORY.md index of {label}."
            if rebased:
                out += " It already had the lines your saves added in this conversation, and they are kept."
            if saved.warnings:
                out += " Notes: " + " ".join(saved.warnings)
            return {"content": [{"text": out}], "status": "success"}
        _remember_own_line(_space_key(session_id, user.user_id, space_id), slug, renaming)
        context = SaveContext(source_session_id=session_id)
        result = await asyncio.to_thread(
            lambda: service.save_entry(
                space_id, user.user_id, user.email, slug, text,
                description=description or None, reason="save", context=context,
                base_content_hash=NEW_FILE if base is None else base,
                replaces=renaming or None,
            )
        )
    except MemoryValidationError as exc:
        if renaming and exc.code == "name_collision":
            return _error(
                f'Not saved: "{slug}" already exists in {label}, so "{renaming}" can\'t take that name, '
                "and both files are unchanged. Pick another name, or tell the member both exist: "
                f"they can delete one from {scopes.edit_place}."
            )
        hint = ""
        if exc.code == "unknown_anchor" and base is None and service is not None:
            hint = await _anchor_hint(service, space_id, session_id, user, slug, text)
        return _error(f"Not saved: {_refused(exc)}{hint}")
    except MemoryEntryNotFoundError:
        return _error(f'Not saved: {label} has no file named "{renaming or slug}".')
    except MemorySpaceConcurrencyError:
        if key is not None:
            _forget_base(key)
        if old_key is not None:
            _forget_base(old_key)
            return _error(
                f"Not saved: '{renaming}' changed since you read it (someone else saved it). "
                "memory_read it again and rename that version."
            )
        if base is None:
            return _error(
                f"Not saved: '{slug}' already exists in {label}. memory_read it first, "
                "then send back the whole list with your change."
            )
        return _error(
            f"Not saved: '{slug}' changed since you read it (someone else saved it). "
            "memory_read it again and make your change on that version."
        )
    except MemorySpacePermissionError:
        return _error(await _refusal(scopes, scope))
    except MemorySpaceNotFoundError:
        return _error(scopes.unavailable)
    except MemorySpaceError as exc:
        return _error(f"Could not save '{slug}': {exc}")
    except ProjectError as exc:  # the first save to "mine" creates the space
        return _error(_project_error(exc))
    # The next save of this file in this conversation builds on this one.
    _remember_base(key, result.ref.content_hash)
    if old_key is not None:
        _forget_base(old_key)
    indexed = await _index_saved_file(service, space_id, scopes, scope, result)
    return {"content": [{"text": _saved(result, label, indexed, scopes.index_budget(scope))}], "status": "success"}


def make_project_memory_save_tool(scopes: ProjectMemoryScopes):
    @tool(context=True)
    async def memory_save(
        scope: Scope,
        slug: str,
        text: str,
        description: str,
        replaces: str = "",
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """Save a memory file, creating it or replacing it whole. It persists across conversations.

        When the member asks you to remember something for them alone (a preference, how
        they want answers, a standing request), save it to "mine" now: this conversation
        alone will not carry it into their next one. Make `description` the rule itself,
        such as "Status checks: reply 'STATUS-OK:' plus one sentence", because that line
        is what their later conversations see. Nothing is saved until this tool returns
        success, so never tell the member something is saved without calling it.

        A file is a list with one fact per "- " line, such as "- The pilot starts
        March 3."; prose and headings are rejected. To change a file, `memory_read` it
        first (a save to a file this conversation hasn't read is refused) and send back
        the whole list: keep each item's `<!-- e:… -->` anchor, add new items without
        one, and leave out items to remove them. Link other files with `[[name]]`. A new
        file's items have no anchors: the system adds them.

        To rename a file, `memory_read` it, then save it under the new name with
        `replaces` set to the old one, keeping its anchors: it moves with its history,
        and the old name stays as an alias so links to it still work. A save under a
        new name without `replaces` makes a second file and leaves the old one as it was.

        `description` is the file's line in that scope's MEMORY.md index, which appears
        in every conversation and is often all a later one reads. Send it on every save,
        in about 100 characters (one over 160 is refused and nothing is saved), and when
        your change makes it wrong (a date, number, name or rule it states), write a new
        one: the index line is rewritten to match it. The save writes that line itself,
        so don't also save MEMORY.md to add or change a file's line.

        "mine" is the member's own and always writable. "project" is shared with every
        member and needs the editor role; a viewer can save to "mine" instead, or use
        `memory_propose`. The slug "MEMORY.md" replaces the index: `memory_read` it first
        and keep one short line per file, such as "- [[vendor]] — vendor decisions".

        Args:
            scope: "project" or "mine".
            slug: The file name: lowercase words joined by "-", optionally grouped
                with "/" (e.g. "decisions/vendor"), or "MEMORY.md" for the index.
            text: The file's items, one "- " line each.
            description: One short line, about 100 characters and never over 160, summing
                up the file as saved; it is the file's MEMORY.md line. For a preference or rule, the rule itself,
                kept that short: the full wording goes in `text`. Ignored for "MEMORY.md".
            replaces: Only to rename a file: its current name. Leave empty otherwise.
        """
        flight = _begin_save(tool_context, scopes, scope, slug)
        try:
            if flight is None:
                await _await_file_saves(tool_context, scopes, scope)
            return await _save_file(scopes, scope, slug, text, description, replaces, tool_context)
        finally:
            _end_save(flight)

    return memory_save


def make_project_memory_propose_tool(scopes: ProjectMemoryScopes):
    @tool(context=True)
    async def memory_propose(
        slug: str, text: str, description: str = "", tool_context: Optional[ToolContext] = None
    ) -> dict[str, Any]:
        """Propose a change to project memory for an editor to review.

        Use it when the member can't save to "project" (a viewer), or asks for a
        change to be reviewed first. The proposal is checked like `memory_save` and
        then waits; nothing changes until an owner or editor approves it, and they
        are notified. Write `text` exactly as for `memory_save`: the whole file, one
        "- " item per line, keeping existing items' anchors.

        Args:
            slug: The project file to create or change, as in `memory_save`.
            text: The whole proposed file, one "- " item per line.
            description: One short line, about 100 characters and never over 160,
                describing the file.
        """
        session_id = _session_of(tool_context)
        return await _propose(scopes, slug, text, description, session_id, unattended=is_headless_session(session_id))

    return memory_propose


async def _propose(
    scopes: ProjectMemoryScopes,
    slug: str,
    text: str,
    description: str,
    session_id: Optional[str],
    *,
    unattended: bool,
) -> dict[str, Any]:
    """Queue a change to project memory for review. ``unattended``: a scheduled run's."""
    from apis.shared.projects.memory_proposals import ProjectMemoryProposals, ProposalProjectError

    try:
        proposal, warnings = await asyncio.to_thread(
            lambda: ProjectMemoryProposals().propose(
                scopes.project_id, scopes.user, slug, text,
                description=description or None,
                proposer_kind="schedule" if unattended else "agent",
                source_session_id=session_id,
            )
        )
    except MemoryValidationError as exc:
        return _error(f"Not proposed: {_refused(exc)}")
    except ProposalProjectError as exc:
        return _error(str(exc))
    except (MemorySpacePermissionError, MemorySpaceNotFoundError):
        return _error(_NOT_A_MEMBER)
    except MemorySpaceError as exc:
        return _error(f"Could not propose '{slug}': {exc}")
    verb = "a change to" if proposal.base_version else "a new file,"
    text_out = (
        f'Proposed {verb} "{proposal.slug}" for review. The project\'s editors have been notified; '
        "it takes effect only if one of them approves it."
    )
    if unattended:
        text_out = "This is a scheduled run, so project memory changes are proposed rather than saved. " + text_out
    if warnings:
        text_out += " Notes: " + " ".join(warnings)
    return {"content": [{"text": text_out}], "status": "success"}


async def _save_index_over_own_lines(
    service: MemorySpaceService, space_id: str, scopes: ProjectMemoryScopes, key: Tuple[str, str, str], text: str
) -> Optional[Tuple[str, Any]]:
    """Retry a conflicted MEMORY.md save on the current index when only our own lines moved it.

    Returns ``(saved_text, IndexSaveResult)``, or None to report the conflict as before.
    The retry is conditional on the index read here, so a teammate's change in between
    is still a conflict.
    """
    user = scopes.user

    def current() -> Tuple[str, Optional[str]]:
        space = service.repository.get_space(space_id)
        return service.read_index(space_id, user.user_id, user.email), getattr(space, "template", None)

    try:
        now, template = await asyncio.to_thread(current)
    except MemorySpaceError:
        return None
    merged = _rebased_index(key, now, text, template)
    if merged is None:
        return None
    try:
        saved = await asyncio.to_thread(
            lambda: service.save_index(
                space_id, user.user_id, user.email, merged,
                base_content_hash=compute_content_hash(now.encode("utf-8")),
            )
        )
    except MemorySpaceConcurrencyError:
        return None
    return merged, saved


async def _index_saved_file(
    service: MemorySpaceService, space_id: str, scopes: ProjectMemoryScopes, scope: str, result: Any
) -> Optional[str]:
    """Keep the saved file's index line in step (``index_saved_file``); its outcome, None if nothing to do, or "failed".

    A new file gets a line; an update whose description changed has its own line
    rewritten. A failure never fails the save, which has committed; the result
    falls back to asking the model to fix the line.
    """
    user = scopes.user
    try:
        return await asyncio.to_thread(
            lambda: service.index_saved_file(
                space_id, user.user_id, user.email, result, max_tokens=scopes.index_budget(scope)
            )
        )
    except Exception:
        logger.warning("Could not index saved memory file in space %s", space_id, exc_info=True)
        return "failed"


async def _refusal(scopes: ProjectMemoryScopes, scope: str) -> str:
    """Why a save was refused. Archived first: an archived project makes everyone a viewer."""
    try:
        if await asyncio.to_thread(scopes.project_is_archived):
            return _ARCHIVED
    except Exception:
        logger.warning("Could not read project %s after a refused memory save", scopes.project_id, exc_info=True)
    if scope == "project":
        return (
            'Only project editors can save to project memory. Save it to "mine" instead, '
            "or use memory_propose so an editor can review and add it."
        )
    return scopes.unavailable


def _project_error(exc: ProjectError) -> str:
    if isinstance(exc, ProjectConflictError):
        return _ARCHIVED
    if isinstance(exc, ProjectNotFoundError):
        return _NOT_A_MEMBER
    return f"Could not set up your memory in this project: {exc}"


def _saved(result: Any, label: str, indexed: Optional[str], budget: int) -> str:
    ref = result.ref
    old = getattr(result, "renamed_from", None)
    if old:
        text = f'Renamed "{old}" to "{ref.slug}" in {label} (version {ref.version}'
    else:
        text = f'Saved "{ref.slug}" to {label} (version {ref.version}'
    text += f", about {ref.tokens:,} tokens)." if ref.tokens is not None else ")."
    if old:
        text += f' There is no "{old}" now; links to [[{old}]] still resolve, as an alias of the new name.'
    suggested = f'"- [[{ref.slug}]] — what it holds"'
    if indexed == "added":
        line = f"- [[{ref.slug}]] — {ref.description}" if ref.description else f"- [[{ref.slug}]]"
        text += f' Added "{line}" to the MEMORY.md index, so it shows in every conversation.'
        if not ref.description:
            text += f" Replace that line with one like {suggested}."
    elif indexed == "over_budget":
        text += (
            f" MEMORY.md is at its {budget:,}-token limit, so it was not indexed. Shorten the index "
            f"(merge or drop lines), then add a line like {suggested}."
        )
    elif indexed == "failed" and ref.version == 1:
        text += f" To show it in every conversation, add a line like {suggested} to MEMORY.md."
    elif indexed == "refreshed":
        text += f' Its MEMORY.md line now reads "- [[{ref.slug}]] — {ref.description}".'
    elif indexed == "link_only":
        text += (
            f" MEMORY.md is at its {budget:,}-token limit, so its line now just links the file. "
            "Shorten the index (merge or drop lines) to describe it there again."
        )
    elif indexed == "failed":
        text += " Its MEMORY.md line could not be updated: memory_read MEMORY.md and make its line match."
    elif indexed is None and ref.description:
        text += (
            f' Its description is unchanged: "{ref.description}". If this change makes that wrong, '
            "save again with one that fits."
        )
    if result.warnings:
        text += " Notes: " + " ".join(result.warnings)
    return text


def make_project_memory_tools(scopes: ProjectMemoryScopes) -> list:
    """The harness's five memory tools, in a fixed order (their specs are prompt-cached)."""
    return [
        make_project_memory_list_tool(scopes),
        make_project_memory_read_tool(scopes),
        make_project_memory_query_tool(scopes),
        make_project_memory_save_tool(scopes),
        make_project_memory_propose_tool(scopes),
    ]
