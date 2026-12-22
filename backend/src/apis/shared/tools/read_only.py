"""The one judgement of whether a tool only reads.

Concurrency (``ToolConcurrencyPlugin``), the action audit (``classify_call``), the quiet
watcher's probe and triage all ask ``runs_in_parallel``, which reads a live tool and asks
:func:`is_read_only` here. A personal-assistant blueprint asks the same function about a
loop source's read call (personal-assistants.md §6.4), from the catalog alone, because
app-api holds no live MCP session. Two places deciding "read-only" separately would
disagree at the edges, so neither may: both call this.

The evidence, in order:

* a built-in tool the stack knows only reads (:data:`PARALLEL_SAFE_TOOLS`, by the name
  the model calls);
* a Gateway ``<target>___WebSearch``, read-only whatever the admin named the target;
* an MCP tool whose server declares ``readOnlyHint`` and not ``destructiveHint``;
* an MCP tool an admin marked ``readOnly`` on its catalog entry, unless the server
  declares it ``destructiveHint``: the server's own word that it destroys wins.

Anything else is not known to be read-only. Standard library only.

At run time the catalog marker reaches :func:`is_read_only` through
:func:`register_catalog_read_only`, which the agent build calls where it already records
the catalog's ``writes`` names for an MCP client, and :func:`catalog_read_only_names`,
which ``runs_in_parallel`` reads. Both are dictionary lookups: no I/O on any path.
"""

from __future__ import annotations

import logging
import weakref
from typing import Any, FrozenSet, Iterable, Optional

logger = logging.getLogger(__name__)

#: Built-in tools that only read, by the name the model calls. A tool belongs here only if
#: two calls to it, or one call beside any other tool, can never touch the same mutable
#: resource.
PARALLEL_SAFE_TOOLS: FrozenSet[str] = frozenset(
    {
        "calculator",
        "document_read",
        "fetch_url_content",
        "get_my_quota",
        "get_my_settings",
        "knowledge_files",
        "list_spreadsheets",
        "project_files",
        "verify_sources",
        "whoami",
    }
)

#: Gateway tools are named ``<target>___<tool>``; Web Search is read-only whatever the
#: admin named the target.
WEB_SEARCH_SUFFIX = "___WebSearch"


def is_read_only(
    tool_name: str,
    *,
    read_only_hint: Optional[bool] = None,
    destructive_hint: Optional[bool] = None,
    catalog_read_only: bool = False,
) -> bool:
    """Whether a call to ``tool_name`` is known to only read. Fails closed.

    Precedence: a stack-known read-only name, then the server's own ``destructiveHint``
    (which beats an admin's ``catalog_read_only`` mark: a server that says it destroys is
    never treated as a read), then ``readOnlyHint`` or the mark. ``catalog_read_only`` is
    false for an entry also marked ``writes``; the catalog write refuses that pair, and
    every reader treats one that got in anyway as a write. Anything unknown is not a read.
    """
    if tool_name in PARALLEL_SAFE_TOOLS:
        return True
    if tool_name.endswith(WEB_SEARCH_SUFFIX):
        return True
    if destructive_hint is True:
        return False
    return read_only_hint is True or catalog_read_only


#: The catalog's ``readOnly`` names per live MCP client, by the name the model calls
#: (``<target>___<tool>`` on the Gateway). Weak, so a client the integration drops takes
#: its entry with it.
_CATALOG_READ_ONLY: "weakref.WeakKeyDictionary[Any, FrozenSet[str]]" = weakref.WeakKeyDictionary()


def register_catalog_read_only(client: Any, names: Iterable[str]) -> None:
    """Record which of ``client``'s tools the catalog marks ``readOnly``; none clears it."""
    if client is None:
        return
    marked = frozenset(names)
    try:
        if marked:
            _CATALOG_READ_ONLY[client] = marked
        else:
            _CATALOG_READ_ONLY.pop(client, None)
    except TypeError:
        # A client that can't be weakly referenced gets no marker: it fails closed.
        logger.debug("Catalog read-only names not recorded for %s", type(client).__name__)


def catalog_read_only_names(client: Any) -> FrozenSet[str]:
    """The names the catalog marks ``readOnly`` on ``client``, or none."""
    if client is None:
        return frozenset()
    try:
        return _CATALOG_READ_ONLY.get(client, frozenset())
    except TypeError:
        return frozenset()
