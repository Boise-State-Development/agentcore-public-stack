"""What a personal copy carries, computed from a blueprint version (personal-assistants §4.1–§4.3).

Pure functions over plain values, with no import beyond the standard library, so the
scheduled-runs worker's lean image can adopt a version with exactly the rules app-api
uses at setup. Everything here is deterministic: the copy's instructions and bindings
reach the cached prompt prefix (system prompt and ``toolConfig``), so the same inputs
must always produce the same bytes and order (CLAUDE.md's prompt-cache contract).

**Instructions are materialized** (§4.2): the version's locked text, then a fixed
separator, then the user's own ``aboutUser``. The Runtime reads ``instructions`` off the
Agent record as it does for every Agent, so a copy costs no read before the first token.

**Bindings are the required tools, then the user's sources** (§4.1, §5), each a whole
``tool`` binding, never a forbidden one, never twice. Required tools come first in the
blueprint's order and sources follow in the user's order, so an edit to either moves
only what changed.

**Scoped refs** (``toolId::mcpToolName``, §5.2) follow one rule here and in the blueprint
check (``checks.py``): forbidding a server forbids every ref of it, and forbidding one of
a server's tools forbids binding the whole server, because a whole-server binding would
carry the forbidden tool with it. The user can still pick the server's other tools one
by one. A source a required ref already covers (the same ref, or the required server
whole) is never bound a second time.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Between the blueprint's instructions and the user's own part. Fixed: changing it
#: rewrites every copy's cached prefix on its next adoption.
ABOUT_USER_SEPARATOR = "\n\n## About the person you work for\n\n"

#: The cap on ``aboutUser`` (§4.1).
MAX_ABOUT_USER_CHARS = 2_000

#: The most sources a user may pick, matching a blueprint's own tool lists.
MAX_SOURCES = 50

TOOL_BINDING_KIND = "tool"
SCOPE_DELIMITER = "::"


def materialize_instructions(blueprint_instructions: str, about_user: Optional[str]) -> str:
    """The copy's ``instructions``: the blueprint's, then the user's own part if any."""
    locked = (blueprint_instructions or "").rstrip()
    about = (about_user or "").strip()
    if not about:
        return locked
    return f"{locked}{ABOUT_USER_SEPARATOR}{about}"


#: The version of the source rules a copy was last written under. A copy written before
#: PA.4 (no ``sourcesRule``) is re-checked once on its current version by the next
#: adoption check, so a forbidden tool it binds through a whole server is dropped
#: without waiting for a publish. Bump it when the rules here change what a copy binds.
SOURCES_RULE = 2


def canonical_ref(ref: str) -> str:
    """A tool ref as the binding resolver reads it: ``base`` or ``base::name``, trimmed.

    The same split as ``apis.shared.tools.scoped_ids.parse_scoped_tool_id`` (which this
    stdlib-only module can't import into the worker's image; a test pins the two
    together): ``"gmail:: send"`` binds ``gmail::send``, and ``"gmail::"`` binds the
    whole server, so every rule here must see them that way.
    """
    ref = (ref or "").strip()
    if SCOPE_DELIMITER not in ref:
        return ref
    base, _, name = ref.partition(SCOPE_DELIMITER)
    base, name = base.strip(), name.strip()
    return f"{base}{SCOPE_DELIMITER}{name}" if name else base


def base_tool_id(ref: str) -> str:
    """The catalog id of a tool ref, scoped (``toolId::mcpToolName``) or bare."""
    return canonical_ref(ref).split(SCOPE_DELIMITER, 1)[0]


def _clean(refs: Iterable[str]) -> List[str]:
    seen: Dict[str, None] = {}
    for raw in refs or []:
        ref = canonical_ref(raw)
        if ref:
            seen.setdefault(ref, None)
    return list(seen)


def is_scoped(ref: str) -> bool:
    return SCOPE_DELIMITER in (ref or "")


def forbidden_server_tools(server: str, forbidden: Sequence[str]) -> List[str]:
    """The scoped refs of ``server`` the blueprint forbids, in the blueprint's order."""
    return [f for f in _clean(forbidden) if is_scoped(f) and base_tool_id(f) == server]


def is_forbidden(ref: str, forbidden: Sequence[str]) -> bool:
    """A ref is forbidden when the blueprint forbids it exactly, forbids its whole server,
    or (for a whole-server ref) forbids any one of that server's tools."""
    ref = canonical_ref(ref)
    blocked = set(_clean(forbidden))
    base = base_tool_id(ref)
    if ref in blocked or base in blocked:
        return True
    return not is_scoped(ref) and bool(forbidden_server_tools(base, forbidden))


def is_covered(ref: str, refs: Sequence[str]) -> bool:
    """``ref`` is already carried by ``refs``: the same ref, or its whole server."""
    ref = canonical_ref(ref)
    held = set(_clean(refs))
    return ref in held or base_tool_id(ref) in held


def own_sources(sources: Iterable[str], required: Sequence[str]) -> List[str]:
    """The user's picks minus what the blueprint already requires (§5.2: required is locked).

    A required tool is the blueprint's, not the user's, so it is never stored as a source:
    it is neither checked against the user's access on a write (the turn degrades with
    notice instead, §5.3) nor kept on the copy if a later version stops requiring it.
    """
    return [ref for ref in _clean(sources) if not is_covered(ref, required)]


def split_sources(sources: Iterable[str], forbidden: Sequence[str]) -> Tuple[List[str], List[str]]:
    """``(kept, removed)``: the user's sources minus what the blueprint forbids (§4.3)."""
    kept: List[str] = []
    removed: List[str] = []
    for ref in _clean(sources):
        (removed if is_forbidden(ref, forbidden) else kept).append(ref)
    return kept, removed


def copy_tool_refs(required: Sequence[str], sources: Sequence[str], forbidden: Sequence[str]) -> List[str]:
    """Required tools first, then the user's sources, each once and none forbidden.

    A required tool is never also forbidden (the blueprint check refuses that), but a
    source is filtered here too, so a copy can never bind a forbidden tool however it
    was written.
    """
    refs: Dict[str, None] = {}
    for ref in _clean(required):
        if not is_forbidden(ref, forbidden):
            refs.setdefault(ref, None)
    kept_required = list(refs)
    for ref in _clean(sources):
        if not is_forbidden(ref, forbidden) and not is_covered(ref, kept_required):
            refs.setdefault(ref, None)
    return list(refs)


def copy_bindings(required: Sequence[str], sources: Sequence[str], forbidden: Sequence[str]) -> List[Dict[str, Any]]:
    """The copy's ``bindings`` as stored: one whole ``tool`` binding per ref (§4.1)."""
    return [{"kind": TOOL_BINDING_KIND, "ref": ref, "config": {}} for ref in copy_tool_refs(required, sources, forbidden)]


def version_tools(content: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
    """``(required, recommended, forbidden)`` from a stored version's ``content`` map."""
    tools = content.get("tools") or {}
    return (
        _clean(tools.get("required") or []),
        _clean(tools.get("recommended") or []),
        _clean(tools.get("forbidden") or []),
    )


def model_config(model_id: Optional[str], provider: Optional[str]) -> Optional[Dict[str, Any]]:
    """The copy's ``modelConfig``: the version's model, with its provider when known."""
    if not model_id:
        return None
    config: Dict[str, Any] = {"modelId": model_id}
    if provider:
        config["provider"] = provider
    return config


def copies_attribute(version: int) -> str:
    """The attribute on the blueprint's ``METADATA`` item counting copies on ``version``."""
    return f"copiesV{int(version)}"


COPIES_ATTRIBUTE_PREFIX = "copiesV"
