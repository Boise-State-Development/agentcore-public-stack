#!/usr/bin/env python3
"""What a chat turn and a conversation cost, and what a ceiling would have stopped.

The measurement step of docs/specs/turn-spend-guard-and-admin-cost-views.md
§4.7. **It never calls AWS.** It reads ``C#`` cost rows exported with the AWS
CLI, so the only access a deployment has to allow is a ``Scan``. **Content-free**:
the export below projects ids, costs and turn markers, and the report prints
counts and dollars only, never a session or user id. The export itself does hold
ids, so delete it afterwards.

**A turn** is a run of ``chat`` calls on one ``(user, session)`` ending on the
row that carries ``turnDurationMs`` (``ledger_rollups.is_turn_row``), which is
on every turn's last row from ``MARKED_SINCE``. Older calls belong to no turn:
unmarked, they would all merge into the first later turn of a user who came
back, and read as one very expensive turn. A turn that paused for the user is
joined to the leg that follows it, because the guard carries its running total
through a pause (§4.6). An abandoned pause followed by a new question is joined
too, so a joined turn's cost is an upper bound.

**A conversation** is every priced row of a session that had a turn in the
range, side calls and rows older than ``--since`` included: the guard would
compare the session's lifetime cost, which counts them.

**A call without a cost is unknown, never $0.** A turn holding one is left out
and counted. So is a trailing run of calls with no end marker.

**What a ceiling would have done.** The guard acts between tool rounds, so a
turn is stopped only if it was at the ceiling with a call still to come, and
the spend avoided is what came after the call that reached it. A turn that
passes the ceiling on its last call is over it and is not stopped. This replays
what happened: it can't tell a runaway turn from a legitimate expensive one.

Usage::

    aws dynamodb scan --table-name <prefix>-sessions-metadata --output json \\
        --filter-expression 'begins_with(SK, :c)' \\
        --expression-attribute-values '{":c": {"S": "C#"}}' \\
        --projection-expression 'userId, sessionId, messageId, #t, callKind, modelInfo.modelId, #c, turnDurationMs, #o, usageEstimated' \\
        --expression-attribute-names '{"#t": "timestamp", "#c": "cost", "#o": "outcome"}' > rows.json
    cd backend
    uv run python scripts/turn_cost_distribution.py rows.json [--since 2026-10-01] [--until 2026-12-01]

On a large table add ``--segment N --total-segments M`` and pass every file.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from apis.shared.sessions.ledger_rollups import call_kind, is_turn_row  # noqa: E402

DEFAULT_SINCE = "2026-10-01"
#: The first full day every turn's last row carried ``turnDurationMs`` (it shipped the day before).
MARKED_SINCE = "2026-09-21"
QUANTILES = (0.5, 0.9, 0.99, 0.999, 0.9999)
#: A percentile needs this many observations above it, or it is one outlier's value.
MIN_ABOVE = 5
TURN_CEILINGS = (0.5, 1.0, 2.0, 3.0, 5.0, 10.0)
CONVERSATION_CEILINGS = (2.0, 5.0, 10.0, 20.0, 50.0)

Row = Mapping[str, Any]
Key = Tuple[str, str]


@dataclass(frozen=True)
class Turn:
    user: str
    session: str
    ended: str
    model: str
    outcome: str
    costs: Tuple[float, ...]
    estimated: bool = False

    @property
    def cost(self) -> float:
        return math.fsum(self.costs)


@dataclass(frozen=True)
class Conversation:
    user: str
    session: str
    #: ``(cost, is_turn_end)`` for each priced row, oldest first.
    rows: Tuple[Tuple[float, bool], ...]
    unpriced: int = 0

    @property
    def cost(self) -> float:
        return math.fsum(c for c, _ in self.rows)


@dataclass
class Skipped:
    unpriced_turns: int = 0
    unfinished_calls: int = 0
    joined_pauses: int = 0


@dataclass
class Measured:
    turns: List[Turn] = field(default_factory=list)
    conversations: List[Conversation] = field(default_factory=list)
    skipped: Skipped = field(default_factory=Skipped)


def row_cost(row: Row) -> Optional[float]:
    """The call's dollars, or None when it was never priced. A breakdown reads its ``total``."""
    value = row.get("cost")
    if isinstance(value, Mapping):
        value = value.get("total")
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if math.isfinite(amount) else None


def _ended(row: Row) -> str:
    return str(row.get("timestamp") or "")


def _in_range(row: Row, since: str, until: Optional[str]) -> bool:
    return _ended(row) >= since and (until is None or _ended(row) < until)


def measure(rows: Iterable[Row], *, since: str, until: Optional[str] = None) -> Measured:
    """Turns that ended in ``[since, until)``, and the conversations they belong to."""
    sessions: Dict[Key, List[Row]] = defaultdict(list)
    for row in rows:
        sessions[(str(row.get("userId")), str(row.get("sessionId")))].append(row)

    out = Measured()
    for (user, session), calls in sessions.items():
        calls.sort(key=_ended)
        turns = _session_turns(user, session, calls, since, until, out.skipped)
        if not turns:
            continue
        out.turns.extend(t for t in turns if t is not None)
        costs = [(row_cost(r), is_turn_row(r)) for r in calls if until is None or _ended(r) < until]
        priced = tuple((c, end) for c, end in costs if c is not None)
        out.conversations.append(Conversation(user, session, priced, unpriced=len(costs) - len(priced)))
    return out


def _session_turns(
    user: str, session: str, calls: Sequence[Row], since: str, until: Optional[str], skipped: Skipped,
) -> List[Optional[Turn]]:
    """This session's turns; ``None`` stands for one that ran but can't be priced."""
    turns: List[Optional[Turn]] = []
    pending: List[Row] = []
    pauses = 0
    chat = [r for r in calls if call_kind(r) == "chat" and _ended(r) >= MARKED_SINCE]
    for index, row in enumerate(chat):
        pending.append(row)
        if not is_turn_row(row):
            continue
        if row.get("outcome") == "paused" and index + 1 < len(chat):
            pauses += 1
            continue
        group, joined = pending, pauses
        pending, pauses = [], 0
        if not _in_range(row, since, until):
            continue
        skipped.joined_pauses += joined
        costs = [row_cost(r) for r in group]
        if any(c is None for c in costs):
            skipped.unpriced_turns += 1
            turns.append(None)
            continue
        turns.append(Turn(
            user=user, session=session, ended=_ended(row),
            model=str((row.get("modelInfo") or {}).get("modelId") or "unknown"),
            outcome=str(row.get("outcome") or "unknown"),
            costs=tuple(c for c in costs if c is not None),
            estimated=any(r.get("usageEstimated") for r in group),
        ))
    skipped.unfinished_calls += sum(_in_range(r, since, until) for r in pending)
    return turns


def quantile(ordered: Sequence[float], q: float) -> Optional[float]:
    """Nearest-rank percentile of a sorted list, or None with too few values above it."""
    rank = math.ceil(round(q * len(ordered), 9))
    if rank < 1 or (q > 0.5 and len(ordered) - rank < MIN_ABOVE):
        return None
    return ordered[rank - 1]


def turn_ceiling(turns: Sequence[Turn], ceiling: float) -> Dict[str, float]:
    """Turns that reached the ceiling, and those with a call still to come when they did."""
    over = stopped = 0
    avoided = 0.0
    users = set()
    for turn in turns:
        running = 0.0
        for index, cost in enumerate(turn.costs):
            running += cost
            if running < ceiling:
                continue
            over += 1
            if index + 1 < len(turn.costs):
                stopped += 1
                avoided += math.fsum(turn.costs[index + 1:])
                users.add(turn.user)
            break
    return {"over": over, "stopped": stopped, "users": len(users), "avoided": avoided}


def conversation_ceiling(conversations: Sequence[Conversation], ceiling: float) -> Dict[str, float]:
    """Conversations that reached the ceiling, and the turns and spend that came after."""
    reached = refused = 0
    avoided = 0.0
    users = set()
    for conversation in conversations:
        running = 0.0
        for index, (cost, _) in enumerate(conversation.rows):
            running += cost
            if running < ceiling:
                continue
            reached += 1
            users.add(conversation.user)
            rest = conversation.rows[index + 1:]
            avoided += math.fsum(c for c, _ in rest)
            refused += sum(1 for _, end in rest if end)
            break
    return {"reached": reached, "users": len(users), "refused": refused, "avoided": avoided}


def _usd(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"${value:,.2f}" if value >= 1 else f"${value:.4f}"


def _share(part: float, whole: float) -> str:
    return f"{part / whole * 100:.2f}%" if whole > 0 else "—"


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> List[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(r) + " |" for r in rows] + [""]


def _distribution(label: str, costs: Iterable[float], whole: float) -> List[str]:
    ordered = sorted(costs)
    total = math.fsum(ordered)
    cells = [label, f"{len(ordered):,}", _usd(total / len(ordered) if ordered else None)]
    cells += [_usd(quantile(ordered, q)) for q in QUANTILES]
    return cells + [_usd(ordered[-1] if ordered else None), _share(total, whole)]


def _by(turns: Sequence[Turn], key: Callable[[Turn], str]) -> List[Tuple[str, List[Turn]]]:
    groups: Dict[str, List[Turn]] = defaultdict(list)
    for turn in turns:
        groups[key(turn)].append(turn)
    return sorted(groups.items(), key=lambda g: (-len(g[1]), g[0]))


def render(measured: Measured, *, since: str, until: Optional[str], top: int) -> str:
    turns, conversations, skipped = measured.turns, measured.conversations, measured.skipped
    spend = math.fsum(t.cost for t in turns)
    lifetime = math.fsum(c.cost for c in conversations)
    header = ["", "n", "mean", *(f"p{q * 100:g}" for q in QUANTILES), "max", "share of spend"]
    out = [
        f"# Turn and conversation cost, {since} to {until or 'now'}", "",
        f"- {len(turns):,} turns ({_usd(spend)}) by {len({t.user for t in turns}):,} users "
        f"in {len(conversations):,} conversations ({_usd(lifetime)})",
        f"- Left out: {skipped.unpriced_turns:,} turns holding a call with no cost, "
        f"{skipped.unfinished_calls:,} calls with no end-of-turn marker",
        f"- {skipped.joined_pauses:,} pauses joined to the leg that followed; "
        f"{sum(t.estimated for t in turns):,} turns include a call whose cost is an estimate",
        f"- {sum(1 for c in conversations if c.unpriced):,} conversations hold a call with no cost, "
        "so their figure is a floor",
        f"- — means fewer than {MIN_ABOVE} values above that percentile", "",
        "## Cost per turn", "",
    ]
    groups = [("all", list(turns))]
    groups += sorted(_by(turns, lambda t: t.ended[:7])) + _by(turns, lambda t: t.model)
    out += _table(header, (_distribution(name, (t.cost for t in group), spend) for name, group in groups))

    out += ["## Cost per conversation", ""]
    out += _table(header, [_distribution("all", (c.cost for c in conversations), lifetime)])

    out += ["## What a per-turn ceiling would have done", ""]
    out += _table(
        ["ceiling", "turns over", "turns stopped", "of all turns", "users", "spend avoided", "of spend"],
        ([f"${c:g}", f"{r['over']:,}", f"{r['stopped']:,}", _share(r["stopped"], len(turns)), f"{r['users']:,}",
          _usd(r["avoided"]), _share(r["avoided"], spend)]
         for c in TURN_CEILINGS for r in [turn_ceiling(turns, c)]),
    )
    out += ["## What a per-conversation ceiling would have done", ""]
    out += _table(
        ["ceiling", "conversations", "of all", "users", "later turns refused", "spend avoided", "of spend"],
        ([f"${c:g}", f"{r['reached']:,}", _share(r["reached"], len(conversations)), f"{r['users']:,}",
          f"{r['refused']:,}", _usd(r["avoided"]), _share(r["avoided"], lifetime)]
         for c in CONVERSATION_CEILINGS for r in [conversation_ceiling(conversations, c)]),
    )
    out += [f"## The {top} most expensive turns", ""]
    out += _table(
        ["cost", "calls", "dearest call", "model", "month", "outcome"],
        ([_usd(t.cost), f"{len(t.costs)}", _usd(max(t.costs)), t.model, t.ended[:7], t.outcome]
         for t in sorted(turns, key=lambda t: -t.cost)[:top]),
    )
    return "\n".join(out)


def _plain(value: Mapping[str, Any]) -> Any:
    """One DynamoDB-JSON value (``{"S": "x"}``) as a plain one."""
    (kind, inner), = value.items()
    if kind == "M":
        return {k: _plain(v) for k, v in inner.items()}
    if kind == "L":
        return [_plain(v) for v in inner]
    if kind == "N":
        return float(inner)
    return None if kind == "NULL" else inner


def read_exports(paths: Iterable[Path]) -> Iterator[Dict[str, Any]]:
    for path in paths:
        for item in json.loads(path.read_text(encoding="utf-8"))["Items"]:
            yield {k: _plain(v) for k, v in item.items()}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exports", nargs="+", type=Path, help="JSON written by the `aws dynamodb scan` above")
    parser.add_argument("--since", default=DEFAULT_SINCE, help="first UTC date, inclusive (YYYY-MM-DD)")
    parser.add_argument("--until", help="last UTC date, exclusive (YYYY-MM-DD)")
    parser.add_argument("--top", type=int, default=10, help="how many of the most expensive turns to list")
    args = parser.parse_args(argv)
    if args.since < MARKED_SINCE:
        parser.error(f"--since must be {MARKED_SINCE} or later: older turns have no end marker")

    measured = measure(read_exports(args.exports), since=args.since, until=args.until)
    if not measured.turns:
        print("No priced turns in the range.")
        return 1
    print(render(measured, since=args.since, until=args.until, top=args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
