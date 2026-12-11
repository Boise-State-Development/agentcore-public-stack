"""The user closes an open loop themselves (``personal-assistants.md`` §6.4 step 3, OL.3).

``POST /threads/{scope}/loops/{loopId}/done`` is the one caller: the web Notes panel's Done
and iOS's swipe-to-done. The server, not the client, rebuilds the notes, so neither client
has to encode the whole notes body to close one loop.

Closing removes the loop and records it as a dated What lands line, so the next brief and
the night's sweep see that the user dealt with it rather than that it vanished. A For the brief
line about the same item goes too (:func:`describes_loop`), or the next brief raises what the
user just marked done. Pure: the
route reads the thread, calls :func:`mark_loop_done`, and writes under ``notesVersion``.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .models import NOTE_LINE_MAX_CHARS, NOTES_MAX_CHARS, WHAT_LANDS_MAX, OpenLoop, ThreadNotes

#: A loop id as :func:`~apis.shared.threads.models.open_loop_id` derives it.
LOOP_ID_PATTERN = r"^loop-[0-9a-f]{12}$"
LOOP_ID_RE = re.compile(LOOP_ID_PATTERN)

#: What the What lands line says after its date, so the sweep and the brief read it as the user's act.
DONE_LINE_PREFIX = "Marked done: "

#: Sections in the order :class:`ThreadNotes` holds them; the trim reads their sizes.
_SECTIONS = ("for_the_brief", "talked_through", "what_lands", "about_user", "requests")

def _zone(timezone_name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def done_line(loop: OpenLoop, at: datetime, timezone_name: Optional[str]) -> str:
    """``Thu Dec 4: Marked done: Reply to Sam about the deadline extension``, in the thread's zone.

    Dated with the sweep's own label, so the section reads as one list.
    """
    from .sweep import day_label

    moment = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    local = moment.astimezone(_zone(timezone_name))
    return f"{day_label(local.date().isoformat())}: {DONE_LINE_PREFIX}{loop.text}"[:NOTE_LINE_MAX_CHARS]


#: Share of a loop's content words a For the brief line must hold to be about the same item.
BRIEF_LINE_MATCH_SHARE = 0.6


def describes_loop(line: str, loop: OpenLoop) -> bool:
    """Whether a note line is about ``loop``'s item: most of the loop's content words are in it.

    Date words don't count (``sweep._item_words``), and a loop of fewer than two content words
    matches nothing, so a short loop never takes an unrelated line with it.
    """
    from .sweep import _DATE_PREFIX, _item_words

    wanted = _item_words(loop.text)
    if len(wanted) < 2:
        return False
    have = _item_words(_DATE_PREFIX.sub("", line))
    return len(wanted & have) / len(wanted) >= BRIEF_LINE_MATCH_SHARE


def _fit(sections: Dict[str, List[str]], keep: str) -> None:
    """Drop the oldest lines of the longest section until the notes fit, never the line ``keep``.

    The sweep's rule (``apply_sweep``), so a Done near the cap trims what the sweep would.
    """
    while sum(len(line) for lines in sections.values() for line in lines) > NOTES_MAX_CHARS:
        candidates = [name for name, lines in sections.items() if any(line != keep for line in lines)]
        longest = max(candidates, key=lambda name: sum(len(line) for line in sections[name]))
        lines = sections[longest]
        drop = next(i for i, line in enumerate(lines) if line != keep)
        sections[longest] = lines[:drop] + lines[drop + 1 :]


def mark_loop_done(
    notes: ThreadNotes, loop_id: str, *, at: datetime, timezone_name: Optional[str]
) -> Tuple[ThreadNotes, Optional[OpenLoop]]:
    """The notes with ``loop_id`` closed, and the loop closed; ``(notes, None)`` when it isn't open.

    An unknown id is not an error: a sweep, a brief or another device may have closed it
    already, and the user's intent ("this is done") holds either way.

    A For the brief line about the loop's item is removed. The What lands line goes last (newest last, as the sweep keeps it), the section is held to
    :data:`WHAT_LANDS_MAX`, and the whole to :data:`NOTES_MAX_CHARS`.
    """
    loop = next((candidate for candidate in notes.open_loops if candidate.id == loop_id), None)
    if loop is None:
        return notes, None
    line = done_line(loop, at, timezone_name)
    sections = {name: list(getattr(notes, name)) for name in _SECTIONS}
    sections["for_the_brief"] = [line for line in sections["for_the_brief"] if not describes_loop(line, loop)]
    what_lands = [existing for existing in sections["what_lands"] if existing != line]
    sections["what_lands"] = [*what_lands, line][-WHAT_LANDS_MAX:]
    _fit(sections, keep=line)
    remaining = [candidate for candidate in notes.open_loops if candidate.id != loop_id]
    closed = ThreadNotes.model_validate(
        {
            **sections,
            "open_loops": [candidate.model_dump(by_alias=True) for candidate in remaining],
        }
    )
    return closed, loop
