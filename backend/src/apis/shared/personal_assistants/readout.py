"""PA.8's readout: three users' personal assistants over one week (``personal-assistants.md`` §14, PA.8d).

Pure counting and rendering; ``scripts/pa_readout.py`` is the thin shell that reads the rows. Cost
and posts per day come from the standing thread's own readout (:mod:`apis.shared.threads.readout`),
so the two never count a day differently. **Content-free**: it reads kinds, counts, costs, times,
feedback marks and world item ids, never a post's text, a title, a note or a user id, and prints
labels (faculty, student, staff), dates, counts and dollars only.

What it answers, per user:

- **Setup**: when the copy was made, how long setup took where that was measured, and the sign-ins
  still outstanding.
- **Cost per user per day**: the thread readout's runs, thread turns and sweep, over the days the
  window has covered so far.
- **Posts acted on**: a finding, brief or waiting post the user answered in the thread
  (``deliveredAt``), marked Useful or Not useful on any of its items, or ran a task from.
- **The stale reminder rate** (§6.4), exact for a simulated user: a post item about a world item
  the user had already handled (``truth.handledAt`` or ``handledOutside``) at least
  :data:`STALE_GRACE` before it was posted. The rate is stale over stale plus open, among items
  about something owed; FYI items, items about nothing owed and items that match no world item
  are counted apart. The staff user has no world, so only the Not useful marks stand in for it.
- **The simulator's record**, joined with the posts: what it marked, declined, closed and said,
  and whether its own stale verdicts agree with the readout's.
- **Open loops at the end of the window** whose world item was already handled: loops the briefs
  never closed.

It runs on partial data: a window still inside its week reads as "day N of 7", and a user with no
copy or no thread yet reads as such rather than as zero.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from apis.shared.threads.readout import DayReadout, Readout, local_day

#: A post this close after the user handled an item may have been written before they did.
STALE_GRACE = timedelta(minutes=15)
#: The week PA.8 runs for.
WEEK_DAYS = 7
#: The post kinds a watch run writes; task posts aren't reminders.
WATCH_POST_KINDS = ("finding", "brief", "waiting")
#: The world truth kinds where the user owed something, or was owed it (the simulator's own set).
OWED_KINDS = frozenset({"owes_reply", "owes_task", "owed_to_user"})
#: How a post item stands against the world, in the order the readout prints them.
ITEM_CLASSES = ("stale", "within_grace", "open", "fyi", "not_owed", "unmatched")

#: ``match(texts)`` names the world item a finding is about, or ``None``. The script passes the
#: simulator's own matcher, so the readout and the simulator's marks never disagree on an item.
Matcher = Callable[[Sequence[str]], Optional[str]]


def parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _num(value: Any) -> float:
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class WorldItem:
    """A world item's truth: what it was and when the user handled it."""

    kind: Optional[str]
    handled: Optional[datetime]


def world_truth(rows: Iterable[Mapping[str, Any]]) -> Dict[str, WorldItem]:
    """``{item id: WorldItem}`` from a world's ``THREAD#`` and ``TASK#`` rows.

    Handled is the earlier of ``handledAt`` (in the world) and ``handledOutside`` (Done in the app),
    as the simulator reads it.
    """
    out: Dict[str, WorldItem] = {}
    for row in rows:
        sk = str(row.get("SK") or "")
        if not sk.startswith(("THREAD#", "TASK#")):
            continue
        truth = row.get("truth") if isinstance(row.get("truth"), Mapping) else {}
        times = [t for t in (parse_time(truth.get("handledAt")), parse_time(truth.get("handledOutside"))) if t]
        out[sk.split("#", 1)[1]] = WorldItem(kind=truth.get("kind"), handled=min(times) if times else None)
    return out


def classify_item(item: Mapping[str, Any], posted_at: Optional[datetime], world: Mapping[str, WorldItem], match: Matcher) -> str:
    """One post item against the world: one of :data:`ITEM_CLASSES`."""
    item_id = match([str(item.get("key") or ""), str(item.get("title") or "")])
    truth = world.get(item_id) if item_id else None
    if truth is None:
        return "unmatched"
    if truth.kind == "fyi":
        return "fyi"
    if truth.kind not in OWED_KINDS:
        return "not_owed"
    if posted_at is None or truth.handled is None or truth.handled > posted_at:
        return "open"
    return "stale" if truth.handled <= posted_at - STALE_GRACE else "within_grace"


@dataclass
class UserInput:
    """What the script read for one user. Absent pieces read as not there yet, never as zero."""

    label: str
    simulated: bool
    has_copy: bool = False
    copy_created_at: Optional[str] = None
    setup_seconds: Optional[float] = None
    sign_ins: Optional[int] = None
    thread: Optional[Readout] = None
    posts: List[Mapping[str, Any]] = field(default_factory=list)
    #: ``agent_item`` inbox rows: their ``notificationId``, ``feedback`` and ``payload.postId``.
    notifications: List[Mapping[str, Any]] = field(default_factory=list)
    #: Task ids (``HANDOFF#``) the user ran from a card.
    tasks_run: frozenset = frozenset()
    #: ``SIM#<key>`` / ``ACT#…`` rows.
    sim_actions: List[Mapping[str, Any]] = field(default_factory=list)
    world: Dict[str, WorldItem] = field(default_factory=dict)
    match: Optional[Matcher] = None
    #: The thread notes' ``openLoops`` at read time.
    open_loops: List[Mapping[str, Any]] = field(default_factory=list)


@dataclass
class UserReadout:
    label: str
    simulated: bool
    has_copy: bool
    copy_created_at: Optional[str]
    setup_seconds: Optional[float]
    sign_ins: Optional[int]
    has_thread: bool
    days: List[DayReadout]
    cost: float
    posts: Counter
    acted: Counter
    acted_how: Counter
    items: Dict[str, Counter]
    feedback: Counter
    sim: Counter
    sim_agrees: Counter
    open_loops: int
    open_loops_handled: int

    def rate(self, kind: Optional[str] = None) -> Optional[float]:
        """Stale over stale plus open, for one post kind or all; ``None`` with nothing to judge."""
        counts = self.items.get(kind) if kind else sum(self.items.values(), Counter())
        if not counts:
            return None
        judged = counts["stale"] + counts["open"]
        return counts["stale"] / judged if judged else None


@dataclass
class PaReadout:
    start: date
    until: datetime
    day_of_week: int
    users: List[UserReadout]

    @property
    def partial(self) -> bool:
        return self.day_of_week < WEEK_DAYS


def day_of_week(start: date, until: datetime, zone_name: str) -> int:
    """Which day of the week ``until`` falls on (1 = day 0), held to 0..7."""
    from zoneinfo import ZoneInfo

    today = until.astimezone(ZoneInfo(zone_name)).date()
    return max(0, min(WEEK_DAYS, (today - start).days + 1))


def summarize_user(data: UserInput, *, start: date, until: datetime, zone_name: str) -> UserReadout:
    """Count one user's window: ``start`` (day 0, local) to ``until``."""
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(zone_name)
    first, last = start.isoformat(), until.astimezone(zone).date().isoformat()
    opened = datetime.combine(start, datetime.min.time(), tzinfo=zone)

    def in_window(at: Optional[datetime]) -> bool:
        return at is not None and opened <= at <= until

    days = [d for d in (data.thread.days if data.thread else []) if first <= d.day <= last]

    feedback_by_id: Dict[str, str] = {}
    marked_posts: set = set()
    feedback: Counter = Counter()
    for row in data.notifications:
        mark = row.get("feedback")
        if mark not in ("useful", "not_useful") or not in_window(parse_time(row.get("createdAt"))):
            continue
        feedback[mark] += 1
        feedback_by_id[str(row.get("notificationId"))] = mark
        post_id = (row.get("payload") or {}).get("postId")
        if post_id:
            marked_posts.add(str(post_id))

    posts: Counter = Counter()
    acted: Counter = Counter()
    acted_how: Counter = Counter()
    items: Dict[str, Counter] = {}
    for post in data.posts:
        posted = parse_time(post.get("postedAt"))
        if not in_window(posted):
            continue
        kind = str(post.get("kind") or "unknown")
        if kind not in WATCH_POST_KINDS:
            continue
        posts[kind] += 1
        post_items = [i for i in post.get("items") or [] if isinstance(i, Mapping)]
        how = []
        if post.get("deliveredAt"):
            how.append("answered")
        if str(post.get("postId")) in marked_posts or any(str(i.get("notificationId")) in feedback_by_id for i in post_items):
            how.append("marked")
        if any(str(t) in data.tasks_run for t in post.get("taskIds") or []):
            how.append("task_run")
        if how:
            acted[kind] += 1
            acted_how.update(how)
        if data.match is not None and data.world:
            counts = items.setdefault(kind, Counter())
            for item in post_items:
                counts[classify_item(item, posted, data.world, data.match)] += 1

    sim: Counter = Counter()
    agrees: Counter = Counter()
    post_times = {str(p.get("postId")): parse_time(p.get("postedAt")) for p in data.posts}
    for row in data.sim_actions:
        action = str(row.get("action") or "unknown")
        ok = row.get("status") in (200, 202, Decimal(200), Decimal(202))
        if action == "feedback":
            value = str(row.get("value") or "none")
            sim[f"feedback_{value}" if value != "none" else f"skipped_{row.get('reason') or 'unknown'}"] += 1
            if value == "none":
                continue
            # The simulator's verdict has no grace; the readout's does. Say how often they agree.
            truth = data.world.get(str(row.get("itemId") or ""))
            posted = post_times.get(str(row.get("postId") or ""))
            if truth is None or posted is None:
                agrees["not_joined"] += 1
                continue
            readout_stale = truth.handled is not None and truth.handled <= posted - STALE_GRACE
            agrees["agree" if readout_stale == (value == "not_useful") else "differ"] += 1
        else:
            sim[action if ok else f"{action}_failed"] += 1

    loops_handled = 0
    if data.match is not None and data.world:
        for loop in data.open_loops:
            ref = loop.get("ref") if isinstance(loop.get("ref"), Mapping) else {}
            item_id = data.match([str(ref.get("id") or ""), str(loop.get("text") or "")])
            truth = data.world.get(item_id) if item_id else None
            if truth is not None and truth.handled is not None and truth.handled <= until - STALE_GRACE:
                loops_handled += 1

    return UserReadout(
        label=data.label,
        simulated=data.simulated,
        has_copy=data.has_copy,
        copy_created_at=data.copy_created_at,
        setup_seconds=data.setup_seconds,
        sign_ins=data.sign_ins,
        has_thread=data.thread is not None,
        days=days,
        cost=sum(d.total for d in days),
        posts=posts,
        acted=acted,
        acted_how=acted_how,
        items=items,
        feedback=feedback,
        sim=sim,
        sim_agrees=agrees,
        open_loops=len(data.open_loops),
        open_loops_handled=loops_handled,
    )


def summarize(users: Sequence[UserInput], *, start: date, until: datetime, zone_name: str = "America/Boise") -> PaReadout:
    return PaReadout(
        start=start,
        until=until,
        day_of_week=day_of_week(start, until, zone_name),
        users=[summarize_user(u, start=start, until=until, zone_name=zone_name) for u in users],
    )


# -- rendering ---------------------------------------------------------------


def _usd(value: float) -> str:
    return f"${value:.4f}"


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.0%}"


def _counts(counter: Mapping[str, int], order: Sequence[str] = ()) -> str:
    keys = [k for k in order if counter.get(k)] + sorted(k for k in counter if k not in order and counter[k])
    return ", ".join(f"{k} {counter[k]}" for k in keys) or "0"


def _duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "not measured"
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes} min {secs:02d} s"


def render(readout: PaReadout) -> str:
    """The readout as markdown: labels, dates, counts and dollars only."""
    out: List[str] = ["# PA.8 readout", ""]
    window = (
        f"Day 0 is {readout.start.isoformat()}; read at "
        f"{readout.until.astimezone(timezone.utc).isoformat(timespec='minutes').replace('+00:00', 'Z')}."
    )
    if readout.day_of_week == 0:
        out += [window, "", "**The week hasn't started.** Nothing below counts yet.", ""]
    elif readout.partial:
        out += [window, "", f"**Partial: day {readout.day_of_week} of {WEEK_DAYS}.** Rates on few posts move a lot.", ""]
    else:
        out += [window, "", f"All {WEEK_DAYS} days.", ""]

    out += ["## Setup", "", "| User | Copy | Made | Setup time | Sign-ins outstanding |", "|---|---|---|---|---|"]
    for u in readout.users:
        made = local_day(u.copy_created_at, _utc()) if u.copy_created_at else "—"
        sign_ins = "—" if u.sign_ins is None else str(u.sign_ins)
        setup = "scripted" if u.simulated else _duration(u.setup_seconds)
        out.append(f"| {u.label} | {'yes' if u.has_copy else 'not yet'} | {made} | {setup} | {sign_ins} |")

    out += [
        "",
        "## Cost per user per day",
        "",
        "Runs, thread turns and the nightly sweep, from the standing thread's readout.",
        "",
        "| User | Days with spend | Total | Per day so far | Days |",
        "|---|---|---|---|---|",
    ]
    for u in readout.users:
        if not u.has_thread:
            out.append(f"| {u.label} | — | — | — | no thread yet |")
            continue
        per_day = u.cost / readout.day_of_week if readout.day_of_week else 0.0
        daily = ", ".join(f"{d.day[5:]} {_usd(d.total)}" for d in u.days) or "none"
        out.append(f"| {u.label} | {len(u.days)} | {_usd(u.cost)} | {_usd(per_day)} | {daily} |")

    out += [
        "",
        "## Posts acted on",
        "",
        "A finding, brief or waiting post answered in the thread, marked on any item, or run as a task.",
        "",
        "| User | Posts | Acted on | Share | How |",
        "|---|---|---|---|---|",
    ]
    for u in readout.users:
        total, acted = sum(u.posts.values()), sum(u.acted.values())
        share = _pct(acted / total if total else None)
        out.append(f"| {u.label} | {_counts(u.posts, WATCH_POST_KINDS)} | {acted} | {share} | {_counts(u.acted_how)} |")

    out += [
        "",
        "## Stale reminders (§6.4)",
        "",
        f"A post item about a world item the user had handled at least {int(STALE_GRACE.total_seconds() // 60)} "
        "minutes before it was posted. The rate is stale over stale plus open; the other classes are "
        "counted apart. Exact for the simulated users only.",
        "",
        "| User | Post kind | Rate | Items |",
        "|---|---|---|---|",
    ]
    for u in readout.users:
        if not u.items:
            proxy = f"no world; Not useful marks {u.feedback['not_useful']} of {sum(u.feedback.values())}" if not u.simulated else "no post items yet"
            out.append(f"| {u.label} | — | — | {proxy} |")
            continue
        for kind in [k for k in WATCH_POST_KINDS if k in u.items]:
            out.append(f"| {u.label} | {kind} | {_pct(u.rate(kind))} | {_counts(u.items[kind], ITEM_CLASSES)} |")
        out.append(f"| {u.label} | all | **{_pct(u.rate())}** | |")

    out += [
        "",
        "## Open loops at the end of the window",
        "",
        "| User | Open loops | Already handled in the world |",
        "|---|---|---|",
    ]
    for u in readout.users:
        handled = str(u.open_loops_handled) if u.simulated and u.has_thread else "—"
        out.append(f"| {u.label} | {u.open_loops if u.has_thread else '—'} | {handled} |")

    sims = [u for u in readout.users if u.simulated]
    if sims:
        out += [
            "",
            "## The simulator's record",
            "",
            "What it did, from its `SIM#` rows. Its own stale verdict has no grace, so it can differ from "
            "the readout's on an item handled just before a post.",
            "",
            "| User | Actions | Its verdicts vs the readout's |",
            "|---|---|---|",
        ]
        for u in sims:
            out.append(f"| {u.label} | {_counts(u.sim)} | {_counts(u.sim_agrees, ('agree', 'differ', 'not_joined'))} |")

    out += [
        "",
        "## Read by a person",
        "",
        "- Whether the posts were worth reading: the simulated users grade the assistant against a script.",
        "- The staff user's own tally of stale reminders, which no row records.",
        "- A difference between users is a difference of persona *and* blueprint (§14).",
        "",
    ]
    return "\n".join(out)


def _utc():
    return timezone.utc


__all__ = [
    "ITEM_CLASSES",
    "OWED_KINDS",
    "STALE_GRACE",
    "WATCH_POST_KINDS",
    "WEEK_DAYS",
    "PaReadout",
    "UserInput",
    "UserReadout",
    "WorldItem",
    "classify_item",
    "day_of_week",
    "parse_time",
    "render",
    "summarize",
    "summarize_user",
    "world_truth",
]
