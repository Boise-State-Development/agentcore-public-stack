"""A personal assistant's memory tools: its one space, as ``mine`` (personal-assistants §6.1).

A copy (an Agent record with ``kind: "personal"``) reaches its user's space the way a
project harness reaches a member's ``mine`` space: by scope, not by an Agent binding, so
no ``memory_space`` binding kind is revived (#1621). The space is created at setup and
named on the copy (``personalSpaceId``), so these tools close over its id and the user
and never look it up.

The bodies are the project harness's (:mod:`.project_tools`): the conditional save on
the version this conversation read, the index line a save keeps in step, renames,
anchors, the description limit. Only the specs differ. There is one scope, so the tools
take none, and there is no ``memory_propose``: the user owns the space and nobody
reviews their assistant's saves. A headless run (a brief or a watcher) saves directly,
and memory lint (``MemorySpace.is_assistant_space``) checks what it saves, since those
runs read untrusted text (mail, issues) first.

The four specs are constant, so a copy's ``toolConfig`` never moves with its memory.
The agent cache key carries the space id (``memory_binding_digest``'s personal shape).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from strands import ToolContext, tool

from apis.shared.auth.models import User
from apis.shared.memory.hydration import ASSISTANT_MEMORY_MAX_TOKENS

from .project_tools import _await_file_saves, _begin_save, _end_save, _list_files, _query_files, _read_file, _save_file

_SCOPE = "mine"
_LABEL = "your memory"
_UNATTENDED_INDEX = (
    "This is a scheduled run, so it can't rewrite the MEMORY.md index. Save the fact "
    "in its own file instead: its line is added to the index for you."
)
_UNAVAILABLE = "Your memory is unavailable right now."


@dataclass
class PersonalMemoryScopes:
    """What a personal assistant's tools close over: its space and its user.

    Answers what :mod:`.project_tools`' shared bodies ask of a scope object, with
    one scope, ``mine``, that always exists.
    """

    assistant_id: str
    space_id_value: str
    user: User

    @classmethod
    def for_owner(cls, assistant_id: str, space_id: str, user: User) -> "PersonalMemoryScopes":
        # A copy without the bearer token: the tools may outlive this request in the
        # agent cache and never need it.
        owner = User(email=user.email, user_id=user.user_id, name=user.name, roles=list(user.roles or []))
        return cls(assistant_id, space_id, owner)

    def space_id(self, scope: str) -> Optional[str]:
        return self.space_id_value if scope == _SCOPE else None

    def ensure_personal_space(self) -> str:
        return self.space_id_value

    def project_is_archived(self) -> bool:
        return False

    def label(self, scope: str) -> str:
        return _LABEL

    def index_budget(self, scope: str) -> int:
        return ASSISTANT_MEMORY_MAX_TOKENS

    def missing(self, scope: str) -> str:
        return _UNAVAILABLE

    @property
    def unavailable(self) -> str:
        return _UNAVAILABLE

    @property
    def edit_place(self) -> str:
        return "their Memory page"

    def unattended_index_refusal(self, scope: str) -> Optional[str]:
        # Nobody watches a scheduled run, which reads untrusted mail and issues; a
        # whole-index rewrite there could replace every line the user relies on.
        return _UNATTENDED_INDEX


def make_personal_memory_list_tool(scopes: PersonalMemoryScopes):
    @tool
    async def memory_list() -> dict[str, Any]:
        """List the files in the user's memory, without their content.

        Returns each file's name, description, last update and approximate size in
        tokens. The MEMORY.md index is not listed; read it with `memory_read`.
        """
        return await _list_files(scopes, _SCOPE)

    return memory_list


def make_personal_memory_read_tool(scopes: PersonalMemoryScopes):
    @tool(context=True)
    async def memory_read(slug: str, tool_context: Optional[ToolContext] = None) -> dict[str, Any]:
        """Read one memory file in full.

        Items end with `<!-- e:… -->` anchors. Keep each anchor on its item when you
        save an edited file.

        Args:
            slug: A file name from `memory_list` or a `[[link]]`, or "MEMORY.md" for the index.
        """
        return await _read_file(scopes, _SCOPE, slug, tool_context)

    return memory_read


def make_personal_memory_query_tool(scopes: PersonalMemoryScopes):
    @tool
    async def memory_query(where: dict[str, str]) -> dict[str, Any]:
        """Find memory files by name, description or date, without reading them.

        Args:
            where: Filters, each optional: "text" matches a file's name, description
                or aliases (case-insensitive); "updated_after" is an ISO date such as
                "2026-09-01".
        """
        return await _query_files(scopes, _SCOPE, where)

    return memory_query


def make_personal_memory_save_tool(scopes: PersonalMemoryScopes):
    @tool(context=True)
    async def memory_save(
        slug: str,
        text: str,
        description: str,
        replaces: str = "",
        tool_context: Optional[ToolContext] = None,
    ) -> dict[str, Any]:
        """Save a file to the user's memory, creating it or replacing it whole. It persists across conversations.

        Save what stays true about the user: their people, priorities, preferences and
        how they like things done, not the day's tasks or who owes whom a reply. When
        the user asks you to remember something, save it now: this
        conversation alone will not carry it into the next one. Make `description` the
        fact or rule itself, such as "Status checks: reply 'STATUS-OK:' plus one
        sentence", because that line is what later conversations see. Nothing is saved
        until this tool returns success, so never say something is saved without calling it.

        A file is a list with one fact per "- " line, such as "- Sam runs the budget
        office."; prose and headings are rejected. To change a file, `memory_read` it
        first (a save to a file this conversation hasn't read is refused) and send back
        the whole list: keep each item's `<!-- e:… -->` anchor, add new items without
        one, and leave out items to remove them. Link other files with `[[name]]`. A new
        file's items have no anchors: the system adds them.

        To rename a file, `memory_read` it, then save it under the new name with
        `replaces` set to the old one, keeping its anchors: it moves with its history,
        and the old name stays as an alias so links to it still work. A save under a
        new name without `replaces` makes a second file and leaves the old one as it was.

        `description` is the file's line in MEMORY.md, which appears in every
        conversation and is often all a later one reads. Send it on every save, in
        about 100 characters (one over 160 is refused and nothing is saved), and when
        your change makes it wrong (a date, number, name or rule it states), write a new
        one: the index line is rewritten to match it. The save writes that line itself,
        so don't also save MEMORY.md to add or change a file's line. The slug
        "MEMORY.md" replaces the index: `memory_read` it first and keep one short line
        per file, such as "- [[people/sam]] — budget office lead".

        Args:
            slug: The file name: lowercase words joined by "-", optionally grouped
                with "/" (e.g. "people/sam"), or "MEMORY.md" for the index.
            text: The file's items, one "- " line each.
            description: One short line, about 100 characters and never over 160, summing
                up the file as saved; it is the file's MEMORY.md line. For a preference or rule, the rule itself,
                kept that short: the full wording goes in `text`. Ignored for "MEMORY.md".
            replaces: Only to rename a file: its current name. Leave empty otherwise.
        """
        flight = _begin_save(tool_context, scopes, _SCOPE, slug)
        try:
            if flight is None:
                await _await_file_saves(tool_context, scopes, _SCOPE)
            return await _save_file(scopes, _SCOPE, slug, text, description, replaces, tool_context)
        finally:
            _end_save(flight)

    return memory_save


def make_personal_memory_tools(scopes: PersonalMemoryScopes) -> list:
    """The copy's four memory tools, in a fixed order (their specs are prompt-cached)."""
    return [
        make_personal_memory_list_tool(scopes),
        make_personal_memory_read_tool(scopes),
        make_personal_memory_query_tool(scopes),
        make_personal_memory_save_tool(scopes),
    ]
