"""The standing thread's dev readout (``docs/specs/chief-of-staff-thread.md`` §14, ST.7).

Pure counting and rendering over rows the thread already leaves; ``scripts/thread_readout.py`` is
the thin shell that reads them. **Content-free**: it reads kinds, counts, costs, statuses and
prefix hashes, never a post's text, a message, a note or an id, and prints dates, labels and
numbers only.

What it answers, per local day in the thread's time zone:

- **Cost per day** against §10.2's ≤ ~$0.52: the posting schedules' runs (their ``SCHEDRUN#``
  rows' ``costUsd``), the thread's own turns and the sweep (the day session's ``C#`` rows).
- **Posts per day**, by kind, and how many were answered in the thread (``deliveredAt``).
- **The thread's prefix** (§10.1): within one day session, its chat calls should share one
  ``systemPromptHash`` and one ``toolConfigHash``; anything else is a rewrite to explain.
- **The sweep**: one ``thread_sweep`` call per rotated day, and the notes' size by section.

What it can't answer, listed at the end for a person: repeats Talked through should have caught,
whether the sweep's notes are right, and long-term memory records extracted from ``<check_ins>``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

#: §10.2's estimate for the dev chief of staff's shape, per day.
DAILY_BUDGET_USD = 0.52

_SECTIONS = ("forTheBrief", "talkedThrough", "whatLands", "aboutUser", "requests")


def _zone(name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def local_day(at: Optional[str], zone: ZoneInfo) -> Optional[str]:
    """``YYYY-MM-DD`` of an ISO timestamp in ``zone``; ``None`` when it isn't one."""
    if not at:
        return None
    try:
        moment = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).date().isoformat()


def _num(value: Any) -> float:
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _call_cost(row: Mapping[str, Any]) -> float:
    cost = row.get("cost")
    return _num(cost.get("total")) if isinstance(cost, Mapping) else 0.0


def _kind(row: Mapping[str, Any]) -> str:
    return str(row.get("callKind") or "chat")


@dataclass
class DayReadout:
    day: str
    runs: int = 0
    runs_posted: int = 0
    run_cost: float = 0.0
    run_statuses: Counter = field(default_factory=Counter)
    posts: Counter = field(default_factory=Counter)
    answered: int = 0
    thread_calls: int = 0
    thread_cost: float = 0.0
    sweep_calls: int = 0
    sweep_cost: float = 0.0
    other_calls: Counter = field(default_factory=Counter)
    cache_status: Counter = field(default_factory=Counter)
    system_hashes: int = 0
    tool_hashes: int = 0
    wasted_usd: float = 0.0

    @property
    def total(self) -> float:
        return self.run_cost + self.thread_cost + self.sweep_cost


@dataclass
class Readout:
    days: List[DayReadout]
    notes_lines: Dict[str, int]
    notes_chars: int
    notes_version: int
    recent_lines: int
    sessions: int


def summarize(
    *,
    thread: Mapping[str, Any],
    day_sessions: Sequence[Mapping[str, Any]],
    runs: Iterable[Mapping[str, Any]],
) -> Readout:
    """Count a thread's days.

    ``day_sessions`` holds one entry per day session, ``{"posts": [TPOST# rows], "calls": [C#
    rows]}``; ``runs`` the posting schedules' ``SCHEDRUN#`` rows. A call is counted on the local
    day it was made, a post on the day it was posted and a run on the day it finished.
    """
    zone = _zone(thread.get("timezone"))
    days: Dict[str, DayReadout] = {}

    def at(day: Optional[str]) -> Optional[DayReadout]:
        if not day:
            return None
        if day not in days:
            days[day] = DayReadout(day=day)
        return days[day]

    for run in runs:
        d = at(local_day(run.get("finishedAt"), zone))
        if d is None:
            continue
        d.runs += 1
        d.run_cost += _num(run.get("costUsd"))
        d.run_statuses[str(run.get("status") or "unknown")] += 1
        if run.get("postId"):
            d.runs_posted += 1

    hashes: Dict[str, Dict[str, set]] = defaultdict(lambda: {"system": set(), "tools": set()})
    for session in day_sessions:
        for post in session.get("posts") or []:
            d = at(local_day(post.get("postedAt"), zone))
            if d is None:
                continue
            d.posts[str(post.get("kind") or "unknown")] += 1
            if post.get("deliveredAt"):
                d.answered += 1
        for call in session.get("calls") or []:
            d = at(local_day(call.get("timestamp"), zone))
            if d is None:
                continue
            kind = _kind(call)
            if kind == "thread_sweep":
                d.sweep_calls += 1
                d.sweep_cost += _call_cost(call)
                continue
            if kind != "chat":
                d.other_calls[kind] += 1
                d.thread_cost += _call_cost(call)
                continue
            d.thread_calls += 1
            d.thread_cost += _call_cost(call)
            d.wasted_usd += _num(call.get("wastedUsd"))
            d.cache_status[str(call.get("cacheStatus") or "unknown")] += 1
            fingerprints = call.get("prefixFingerprints")
            if isinstance(fingerprints, Mapping):
                if fingerprints.get("systemPromptHash"):
                    hashes[d.day]["system"].add(fingerprints["systemPromptHash"])
                if fingerprints.get("toolConfigHash"):
                    hashes[d.day]["tools"].add(fingerprints["toolConfigHash"])
    for day, seen in hashes.items():
        days[day].system_hashes = len(seen["system"])
        days[day].tool_hashes = len(seen["tools"])

    notes = thread.get("notes") if isinstance(thread.get("notes"), Mapping) else {}
    lines = {s: len(notes.get(s) or []) for s in _SECTIONS}
    chars = sum(len(str(line)) for s in _SECTIONS for line in notes.get(s) or [])
    return Readout(
        days=[days[k] for k in sorted(days)],
        notes_lines=lines,
        notes_chars=chars,
        notes_version=int(_num(thread.get("notesVersion"))),
        recent_lines=len(thread.get("recent") or []),
        sessions=len(day_sessions),
    )


def _usd(value: float) -> str:
    return f"${value:.4f}"


def render(readout: Readout, *, label: str = "the thread") -> str:
    """The readout as markdown. Dates, counts and dollars only."""
    out: List[str] = [f"# Standing thread readout: {label}", ""]
    out.append(
        f"{len(readout.days)} day(s) over {readout.sessions} day session(s). "
        f"Budget per day (§10.2): {_usd(DAILY_BUDGET_USD)}."
    )
    out += [
        "",
        "## Cost and posts per day",
        "",
        "| Day | Runs (posted) | Run cost | Posts | Answered | Thread turns | Thread cost | Sweep | Total | vs budget |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d in readout.days:
        posts = ", ".join(f"{k} {n}" for k, n in sorted(d.posts.items())) or "0"
        sweep = f"{d.sweep_calls} ({_usd(d.sweep_cost)})" if d.sweep_calls else "0"
        verdict = "over" if d.total > DAILY_BUDGET_USD else "within"
        out.append(
            f"| {d.day} | {d.runs} ({d.runs_posted}) | {_usd(d.run_cost)} | {posts} | {d.answered} | "
            f"{d.thread_calls} | {_usd(d.thread_cost)} | {sweep} | {_usd(d.total)} | {verdict} |"
        )
    out += [
        "",
        "## The thread's prefix (§10.1)",
        "",
        "Within a day, the thread's chat calls should share one system prompt hash and one tool "
        "config hash. More than one is a rewrite to explain.",
        "",
        "| Day | Chat calls | System hashes | Tool hashes | Cache status | Wasted |",
        "|---|---|---|---|---|---|",
    ]
    for d in readout.days:
        if not d.thread_calls:
            continue
        statuses = ", ".join(f"{k} {n}" for k, n in sorted(d.cache_status.items()))
        flag = " ⚠" if d.system_hashes > 1 or d.tool_hashes > 1 else ""
        out.append(
            f"| {d.day} | {d.thread_calls} | {d.system_hashes}{flag} | {d.tool_hashes}{flag} | "
            f"{statuses} | {_usd(d.wasted_usd)} |"
        )
    out += [
        "",
        "## Notes",
        "",
        f"Version {readout.notes_version}, {readout.notes_chars} characters of 6,000; "
        f"{readout.recent_lines} recent line(s) of 12.",
        "",
        "| Section | Lines |",
        "|---|---|",
    ]
    out += [f"| {s} | {n} |" for s, n in readout.notes_lines.items()]
    out += [
        "",
        "## Read by a person",
        "",
        "- Repeats Talked through should have caught: read the week's posts against the notes.",
        "- The sweep's notes: are they right, and is anything missing or invented?",
        "- Long-term memory records extracted from `<check_ins>` text (§13, decision 3).",
        "",
    ]
    return "\n".join(out)


__all__ = ["DAILY_BUDGET_USD", "DayReadout", "Readout", "local_day", "render", "summarize"]
