"""A personal assistant turn's memory: its one space, its prompt block, its tools.

Personal assistants §6.1. A copy (``kind: "personal"``) reaches its user's space by
scope, the way a project harness reaches a member's ``mine`` space. The space id is
``personalSpaceId`` on the Agent record the turn has already read, so there is no
pointer to look up.

**Turn-path cost.** :func:`load_personal_memory` makes the lean read a project member's
own space costs, minus the pointer: the space's META (one ``GetItem``) and its
``MEMORY.md`` object (one ``GetObject``). It skips ``resolve_permission``, because only
the copy's owner can run it (``get_assistant_with_access_check``), and checks instead
that the space is this copy's and the caller's. The route starts it as a task as soon
as the Agent is resolved and awaits it at prompt assembly, as it does a harness's, so
it overlaps binding resolution and the knowledge-base search. It logs how long it took
and how long the turn actually waited for it. Both reads go through the process-cached DynamoDB
resource and S3 client, so a warm process reuses its connections instead of paying a
fresh TLS handshake every turn (``turn_path_memory_service``).

A copy without ``personalSpaceId`` (set up while Memory Spaces were off) gets no block
and no tools until ``GET /assistant`` creates its space.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from apis.shared.auth.models import User

logger = logging.getLogger(__name__)


@dataclass
class PersonalMemoryTurn:
    """What one personal assistant turn knows about its memory."""

    assistant_id: str
    personal_space_id: str
    memory_context: str = ""
    load_ms: float = 0.0

    def binding_key(self) -> Dict[str, Any]:
        """The ``memory_binding`` a copy's turn passes to ``get_agent``.

        Its shape (``assistantId`` present, no ``projectId``) selects the personal
        digest in ``memory_binding_digest``, and ``_memory_turn_from_snapshot`` rebuilds
        the tools from it on a resume.
        """
        return {"assistantId": self.assistant_id, "personalSpaceId": self.personal_space_id}


def _read_index(assistant_id: str, space_id: str, user_id: str) -> str:
    from apis.shared.memory.service import turn_path_memory_service

    return turn_path_memory_service().read_assistant_space_index(space_id, assistant_id=assistant_id, user_id=user_id)


async def load_personal_memory(assistant_id: str, space_id: str, user_id: str) -> PersonalMemoryTurn:
    """Read the space's ``MEMORY.md`` and render the turn's memory block.

    Never raises: memory is best-effort context, and a failed read costs the turn
    its block, not the turn. The tools are built either way; each call re-checks
    the space as its owner.
    """
    from apis.shared.memory.hydration import render_assistant_memory
    from apis.shared.memory.service import MemorySpaceNotFoundError

    start = time.perf_counter()
    turn = PersonalMemoryTurn(assistant_id=assistant_id, personal_space_id=space_id)
    try:
        index_text = await asyncio.to_thread(_read_index, assistant_id, space_id, user_id)
        turn.memory_context = render_assistant_memory(index_text)
    except MemorySpaceNotFoundError:
        logger.warning("Personal assistant %s names space %s, which is not its own; skipping", assistant_id, space_id)
    except Exception:
        logger.error("Could not load personal assistant %s memory; continuing without it", assistant_id, exc_info=True)
    turn.load_ms = (time.perf_counter() - start) * 1000
    return turn


async def await_personal_memory(task: "asyncio.Task[PersonalMemoryTurn]") -> PersonalMemoryTurn:
    """Await the turn's memory load and log what it cost the turn.

    ``waitedMs`` is what the turn actually spent here, which is the number the TTFT
    budget cares about; ``loadMs`` is the load itself, most of which ran under the
    knowledge-base search and the binding resolution.
    """
    start = time.perf_counter()
    turn = await task
    waited = (time.perf_counter() - start) * 1000
    logger.info(
        "personal_memory assistant=%s loadMs=%.1f waitedMs=%.1f chars=%d",
        turn.assistant_id, turn.load_ms, waited, len(turn.memory_context),
    )
    return turn


def build_personal_memory_tools(turn: PersonalMemoryTurn, user: User) -> List[Any]:
    """The copy's memory tools, closed over its space and its owner.

    Memoized like a harness's: Strands derives a schema per function on every
    build, which runs before the agent-cache lookup on the path to the first
    token. The same inputs build equivalent tools, and they hold no request
    state (the owner is copied without their token).
    """
    return list(
        _personal_memory_tools(turn.assistant_id, turn.personal_space_id, user.user_id, user.email, user.name)
    )


@functools.lru_cache(maxsize=512)
def _personal_memory_tools(
    assistant_id: str, space_id: str, user_id: str, email: str, name: str
) -> Tuple[Any, ...]:
    from agents.builtin_tools.memory_spaces.personal_tools import (
        PersonalMemoryScopes,
        make_personal_memory_tools,
    )

    owner = User(email=email, user_id=user_id, name=name, roles=[])
    return tuple(make_personal_memory_tools(PersonalMemoryScopes.for_owner(assistant_id, space_id, owner)))
