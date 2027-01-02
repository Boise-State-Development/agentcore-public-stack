"""Which archived object holds which turn, when turn numbers can't be trusted.

An archived turn is keyed by how many messages Memory held before it. When a
session's oldest Memory events expire, every surviving message moves down, so a
turn's position no longer matches the number it was archived under. Comparing
keys alone then sees archived turns as missing (the backfill wrote second copies
of them in December 2026) and turns the live write refused as present.

Both scripts that touch existing objects use these rules instead. Time is the
anchor, because a turn's last message keeps its ``created_at`` whatever its
position: the backfill stamps exactly that time, and the live write stamps the
moment just after it. Pure functions, no AWS.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Set, Tuple

from apis.app_api.sessions.services.retention_pruner import parse_timestamp
from apis.shared.conversation_archive.documents import ArchivedTurn

#: How long after a turn's last message the live write may have stamped it
#: (the end-of-turn work runs first).
LIVE_STAMP_SECONDS = 120.0
#: An object stored this soon after its turn ended was written live, not by a script.
LIVE_WRITE_SECONDS = 900.0


@dataclass(frozen=True)
class StoredTurn:
    """An archived object: the turn in it, and when S3 last stored it."""

    turn: ArchivedTurn
    stored_at: datetime
    etag: str = ""

    @property
    def index(self) -> int:
        return self.turn.message_index

    @property
    def written_live(self) -> bool:
        ended = parse_timestamp(self.turn.created_at)
        return ended is not None and (self.stored_at - ended).total_seconds() <= LIVE_WRITE_SECONDS


def _words(text: str) -> str:
    return " ".join(text.split())


def _same_reply(a: ArchivedTurn, b: ArchivedTurn) -> bool:
    return _words(a.assistant_text) == _words(b.assistant_text)


def _same_question(a: ArchivedTurn, b: ArchivedTurn) -> bool:
    return bool(_words(a.user_text)) and _words(a.user_text) == _words(b.user_text)


def _seconds_after(later: ArchivedTurn, earlier: ArchivedTurn) -> Optional[float]:
    end, start = parse_timestamp(later.created_at), parse_timestamp(earlier.created_at)
    return None if end is None or start is None else (end - start).total_seconds()


# ── Duplicates ───────────────────────────────────────────────────────────────
def may_hold_duplicates(objects: Sequence[Tuple[int, datetime]]) -> bool:
    """Whether a session's ``(number, stored_at)`` pairs could include a renumbered copy.

    Renumbering only ever moves a turn down, so a copy always sits below the
    original and was stored after it. A session stored in order has none, and
    its objects need not be read.
    """
    newest_below: Optional[datetime] = None
    for _, stored_at in sorted(objects):
        if newest_below is not None and newest_below > stored_at:
            return True
        newest_below = stored_at if newest_below is None else max(newest_below, stored_at)
    return False


def _is_copy_of(copy: StoredTurn, original: StoredTurn) -> bool:
    """Whether ``copy`` is a second, renumbered object of ``original``'s turn.

    Strict, because the answer deletes an object. The copy must be a script's
    write that sits below the original and was stored after it, with the same
    reply. Two script-written objects must carry the identical time. Against a
    live original, whose stamp is a little later, the question must match too.
    The question is not compared between two script writes: a renumbered copy
    could pick up another turn's ``displayText``, and the identical time to the
    microsecond already names the turn.
    """
    if copy.written_live or copy.index >= original.index or copy.stored_at <= original.stored_at:
        return False
    if not _same_reply(copy.turn, original.turn):
        return False
    gap = _seconds_after(original.turn, copy.turn)
    if gap is None:
        return False
    if not original.written_live:
        return gap == 0 and (bool(_words(copy.turn.assistant_text)) or _same_question(copy.turn, original.turn))
    return 0 <= gap <= LIVE_STAMP_SECONDS and _same_question(copy.turn, original.turn)


def find_duplicates(stored: Sequence[StoredTurn]) -> List[Tuple[StoredTurn, StoredTurn]]:
    """``(copy, original)`` pairs; an original is never itself a copy.

    Against a live original only the closest script-written turn in time can be
    its copy, so a question asked twice within two minutes keeps both turns.
    """
    pairs: Dict[int, StoredTurn] = {}
    ordered = sorted(stored, key=lambda s: s.stored_at)
    for copy in ordered:
        originals = [o for o in ordered if o.index not in pairs and _is_copy_of(copy, o)]
        for original in originals:
            if original.written_live:
                gap = _seconds_after(original.turn, copy.turn)
                closer = any(
                    other.turn.created_at != copy.turn.created_at
                    and (rival := _seconds_after(original.turn, other.turn)) is not None
                    and 0 <= rival < gap
                    for other in ordered
                    if other is not original
                )
                if closer:
                    continue
            pairs[copy.index] = original
            break
    by_index = {s.index: s for s in stored}
    return [(by_index[index], original) for index, original in sorted(pairs.items())]


# ── Placement ────────────────────────────────────────────────────────────────
def match_archived(turns: Sequence[ArchivedTurn], archived: Sequence[ArchivedTurn]) -> Dict[int, int]:
    """Position in ``turns`` → the number that turn is archived under.

    One to one, closest in time first. Any shared words are enough here: a
    wrong match leaves one turn unwritten, where a missed one writes a copy.
    """
    candidates = []
    for position, turn in enumerate(turns):
        for other in archived:
            gap = _seconds_after(other, turn)
            if gap is None or abs(gap) > LIVE_STAMP_SECONDS:
                continue
            same_reply = bool(_words(turn.assistant_text)) and _same_reply(turn, other)
            if gap == 0 or same_reply or _same_question(turn, other):
                # Of a copy and its original, the original has the higher number.
                candidates.append((abs(gap), -other.message_index, position))
    matched: Dict[int, int] = {}
    taken: Set[int] = set()
    for _, negative_index, position in sorted(candidates):
        if position not in matched and -negative_index not in taken:
            matched[position] = -negative_index
            taken.add(-negative_index)
    return matched


def place_missing(turns: Sequence[ArchivedTurn], archived: Sequence[ArchivedTurn]) -> List[ArchivedTurn]:
    """The turns not archived yet, each under a free number that keeps the order.

    ``turns`` are numbered by today's positions. A missing turn takes the same
    offset as its nearest archived neighbour. Where that number is used or out
    of order, it goes after everything archived, as the live write does.
    """
    matched = match_archived(turns, archived)
    used = {turn.message_index for turn in archived}
    placed: List[ArchivedTurn] = []
    floor = -1
    for position, turn in enumerate(turns):
        if position in matched:
            floor = max(floor, matched[position])
            continue
        before = [p for p in matched if p < position]
        after = [p for p in matched if p > position]
        ceiling = min((matched[p] for p in after), default=None)
        neighbour = max(before) if before else min(after) if after else None
        index: Optional[int] = None
        if neighbour is not None:
            index = turn.message_index + matched[neighbour] - turns[neighbour].message_index
        if index is None or index in used or index <= floor or (ceiling is not None and index >= ceiling):
            index = max(used, default=-2) + 2
        used.add(index)
        if ceiling is None:
            floor = max(floor, index)
        placed.append(replace(turn, message_index=index))
    return placed
