"""A personal assistant's schedules (personal-assistants §4.4 step 4, §7).

Setup creates each of the blueprint's schedules as the user's own **personal** watch
schedule on the copy: no project, ``postToThread``, no ``enabledTools`` snapshot (a run
of the copy uses the copy's bindings), the blueprint's budget, run window and switches.
Every one carries a link to the blueprint schedule it came from:

* ``blueprintScheduleId``: the blueprint schedule's stable id, which names it in every
  later version wherever it sits in the list (``role`` is kept for display only);
* ``blueprintVersion``: the version the schedule was last reconciled with;
* ``blueprintPromptHash`` / ``blueprintPromptVersion`` and ``blueprintInstructionsHash`` /
  ``blueprintInstructionsVersion``: for each text, a hash of what the blueprint gave it
  and the version that text came from.

**Syncing.** A text follows the copy's version only while it still hashes to what the
blueprint gave; a text that doesn't is the user's edit and is kept (§7). The two texts are
judged apart, so editing the standing instructions never stops the prompt from following.
Because each text keeps its own version, a user who edits a text and later puts the
blueprint's back follows again from the next read. ``actWithoutAsking`` is narrowed: an
exemption the new version took away from this schedule is taken away from the copy, while
one the user added stays. A blueprint that no longer has the schedule's id **detaches** it:
the hashes are removed, so it never follows another schedule's text, and it stays the
user's to keep or delete. Times, budget, window and ``includeHeld`` are the user's and
never synced.

Each sync is one conditional ``UpdateItem`` on everything it read, so a user's edit that
lands between the read and the write wins, and a lost or failed sync is retried on the
next read. Both adopters sync: app-api's ``GET``/``PATCH /assistant`` syncs every schedule
of the copy, and the scheduled-runs worker syncs the schedule it is about to run, after
``adopt_before_run``, so this run already uses the new text. Neither path is a turn.

Standard library, ``boto3`` and ``scheduled_prompts`` only, because the scheduled-runs
image bundles no Agent model (``tests/supply_chain/test_lambda_image_imports.py``).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from apis.shared.scheduled_prompts.models import ActiveHours, ScheduledPrompt

from .adoption import PERSONAL_KIND, is_conditional_failure, read_version_item

logger = logging.getLogger(__name__)

#: A weekly blueprint schedule that names no weekday runs on Monday.
DEFAULT_WEEKDAY = 0

_ROLE_LABELS = {"brief": "brief", "watch": "check-in"}


def text_hash(text: Optional[str]) -> str:
    """The hash a schedule keeps of a text the blueprint gave it.

    ``None`` and ``""`` agree, and line endings are normalized, so a text that comes back
    from a client with ``\\n`` where the blueprint had ``\\r\\n`` still reads as untouched.
    """
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _int(value: Any) -> Optional[int]:
    return None if value is None else int(value)


def blueprint_schedule_by_id(content: Dict[str, Any], schedule_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """The version's schedule with ``schedule_id``, or ``None`` if it has none."""
    if not schedule_id:
        return None
    for schedule in content.get("schedules") or []:
        if schedule.get("id") == schedule_id:
            return schedule
    return None


def schedule_label(assistant_name: str, role: str, position: int) -> str:
    """``"Ada: brief"``, ``"Ada: check-in"``, ``"Ada: check-in 2"``: the assistant's name first (§7)."""
    label = _ROLE_LABELS.get(role, role)
    if position:
        label = f"{label} {position + 1}"
    return f"{(assistant_name or 'Assistant').strip()}: {label}"[:200]


def setup_schedule_args(
    version_item: Dict[str, Any],
    *,
    assistant_id: str,
    assistant_name: str,
    timezone_name: str,
    brief_hour: Optional[int] = None,
    default_budget: Optional[Decimal] = None,
    may_exempt: Optional[Any] = None,
    only_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """``create_scheduled_prompt`` keyword arguments for each of a version's schedules.

    ``only_id`` keeps the one schedule with that id (adding it back, §7), labelled as setup
    would have labelled it.

    Pure. The caller adds the user's id and email. ``brief_hour`` is the hour the user
    chose for the brief, which replaces the blueprint's on a brief with a time of day.
    ``default_budget`` fills in a budget the blueprint left out on a schedule that needs
    one (the blueprint model refuses that, but a version is data). ``may_exempt`` keeps
    only the ``actWithoutAsking`` entries the user's role grants, as ``POST /schedules``
    refuses the rest.
    """
    from apis.shared.scheduled_prompts.budget import requires_budget
    from apis.shared.scheduled_prompts.service import interval_to_minutes

    content = version_item.get("content") or {}
    version = int(version_item["version"])
    instructions = content.get("standingInstructions") or None
    seen: Dict[str, int] = {}
    out: List[Dict[str, Any]] = []
    for s in content.get("schedules") or []:
        role = str(s.get("role") or "watch")
        position = seen.get(role, 0)
        seen[role] = position + 1
        cadence = s.get("cadence") or "daily"
        interval_value = _int(s.get("intervalValue")) if cadence == "interval" else None
        interval_unit = s.get("intervalUnit") if cadence == "interval" else None
        hour = _int(s.get("hourLocal"))
        if role == "brief" and cadence != "interval" and brief_hour is not None:
            hour = brief_hour
        budget = s.get("maxCostPerDay")
        if budget is None and requires_budget(cadence, interval_to_minutes(interval_value, interval_unit)):
            budget = default_budget
        window = s.get("activeHours") if cadence == "interval" else None
        exemptions = [e for e in s.get("actWithoutAsking") or [] if may_exempt is None or may_exempt(e)]
        if only_id is not None and s.get("id") != only_id:
            continue
        prompt_text = s.get("promptText") or ""
        link: Dict[str, Any] = {
            "blueprintScheduleRole": role,
            "blueprintVersion": version,
        }
        if s.get("id"):
            # A version from before schedules had ids can't be followed: nothing names it later.
            link.update(
                blueprintScheduleId=s["id"],
                blueprintPromptHash=text_hash(prompt_text),
                blueprintPromptVersion=version,
                blueprintInstructionsHash=text_hash(instructions),
                blueprintInstructionsVersion=version,
            )
        out.append(
            {
                "label": schedule_label(assistant_name, role, position),
                "prompt_text": prompt_text,
                "cadence": cadence,
                "hour_local": hour if hour is not None else 0,
                "timezone_name": timezone_name,
                "weekday": (_int(s.get("weekday")) if s.get("weekday") is not None else DEFAULT_WEEKDAY)
                if cadence == "weekly"
                else None,
                "interval_value": interval_value,
                "interval_unit": interval_unit,
                "assistant_id": assistant_id,
                # A run of the copy uses the copy's bindings; a snapshot is for the default agent (§7).
                "enabled_tools": None,
                "mode": "watch",
                "max_cost_per_day": Decimal(str(budget)) if budget is not None else None,
                "act_without_asking": exemptions or None,
                "standing_instructions": instructions,
                "include_held": bool(s.get("includeHeld")) and role == "brief",
                "post_to_thread": True,
                "active_hours": ActiveHours.model_validate(window) if window else None,
                "blueprint_link": link,
            }
        )
    return out


def schedule_summaries(content: Dict[str, Any], assistant_name: str) -> List[Dict[str, Any]]:
    """Each of a version's schedules as a client shows it, labelled as setup labels it. Pure.

    camelCase keys, for ``BlueprintScheduleSummary``. A time of day is left out of an
    interval, and a weekday out of anything but a weekly schedule.
    """
    seen: Dict[str, int] = {}
    out: List[Dict[str, Any]] = []
    for s in content.get("schedules") or []:
        role = str(s.get("role") or "watch")
        position = seen.get(role, 0)
        seen[role] = position + 1
        cadence = str(s.get("cadence") or "daily")
        interval = cadence == "interval"
        weekday = s.get("weekday") if s.get("weekday") is not None else DEFAULT_WEEKDAY
        out.append(
            {
                "id": s.get("id"),
                "role": role,
                "label": schedule_label(assistant_name, role, position),
                "cadence": cadence,
                "hourLocal": None if interval else _int(s.get("hourLocal")),
                "weekday": _int(weekday) if cadence == "weekly" else None,
                "intervalValue": _int(s.get("intervalValue")) if interval else None,
                "intervalUnit": s.get("intervalUnit") if interval else None,
                "activeHours": s.get("activeHours") if interval else None,
            }
        )
    return out


def missing_schedule_ids(content: Dict[str, Any], schedules: Iterable[ScheduledPrompt]) -> List[str]:
    """The version's schedule ids no schedule of the copy is linked to, in blueprint order. Pure.

    A schedule from a version without ids can't be told apart from another, so it is never
    reported missing.
    """
    linked = {s.blueprint_schedule_id for s in schedules if s.blueprint_schedule_id}
    return [str(s["id"]) for s in content.get("schedules") or [] if s.get("id") and s["id"] not in linked]


def is_setup_schedule(schedule: ScheduledPrompt) -> bool:
    """A personal schedule setup made for some copy (it carries a blueprint link)."""
    return schedule.blueprint_schedule_role is not None and not schedule.project_id


def copy_schedules(schedules: Iterable[ScheduledPrompt], assistant_id: str) -> List[ScheduledPrompt]:
    """The personal schedules that run ``assistant_id``, in a stable order."""
    mine = [s for s in schedules if s.assistant_id == assistant_id and not s.project_id]
    return sorted(
        mine,
        key=lambda s: (
            s.blueprint_schedule_role is None,
            {"brief": 0, "watch": 1}.get(s.blueprint_schedule_role or "", 2),
            s.created_at,
            s.schedule_id,
        ),
    )


def follows_blueprint(schedule: ScheduledPrompt) -> bool:
    """Whether a new version can still change this schedule's text (it isn't detached)."""
    return bool(schedule.blueprint_schedule_id) and (
        schedule.blueprint_prompt_hash is not None or schedule.blueprint_instructions_hash is not None
    )


def is_customized(schedule: ScheduledPrompt) -> bool:
    """The user has edited a text a new version would otherwise replace."""
    if not follows_blueprint(schedule):
        return False
    return (
        schedule.blueprint_prompt_hash is not None and text_hash(schedule.prompt_text) != schedule.blueprint_prompt_hash
    ) or (
        schedule.blueprint_instructions_hash is not None
        and text_hash(schedule.standing_instructions) != schedule.blueprint_instructions_hash
    )


# ── sync on adoption ─────────────────────────────────────────────────────────


@dataclass
class SyncPlan:
    """What one schedule's sync to ``version`` writes. Pure data, from ``plan_sync``."""

    version: int
    prompt_text: Optional[str] = None
    prompt_hash: Optional[str] = None
    #: ``""`` removes the standing instructions; ``None`` leaves them.
    standing_instructions: Optional[str] = None
    instructions_hash: Optional[str] = None
    #: The narrowed ``actWithoutAsking`` (``[]`` removes it); ``None`` leaves it.
    act_without_asking: Optional[List[str]] = None
    #: The blueprint dropped this schedule: remove the hashes so nothing follows again.
    detach: bool = False
    #: Texts the user had edited, which the sync leaves alone.
    kept: List[str] = field(default_factory=list)

    @property
    def changes_text(self) -> bool:
        return self.prompt_text is not None or self.standing_instructions is not None


def _text_behind(current: Optional[str], stored_hash: Optional[str], text_version: Optional[int], version: int) -> bool:
    return stored_hash is not None and int(text_version or 0) < version and text_hash(current) == stored_hash


def needs_sync(schedule: ScheduledPrompt, version: int) -> bool:
    """Whether ``schedule`` has anything to take from ``version``. No I/O."""
    if schedule.blueprint_schedule_role is None:
        return False
    if int(schedule.blueprint_version or 0) < version:
        return True
    # A text the user put back to the blueprint's after an earlier version kept their edit.
    return _text_behind(
        schedule.prompt_text, schedule.blueprint_prompt_hash, schedule.blueprint_prompt_version, version
    ) or _text_behind(
        schedule.standing_instructions,
        schedule.blueprint_instructions_hash,
        schedule.blueprint_instructions_version,
        version,
    )


def plan_sync(
    schedule: ScheduledPrompt,
    version: int,
    content: Dict[str, Any],
    previous: Optional[Dict[str, Any]] = None,
) -> Optional[SyncPlan]:
    """What ``schedule`` should take from ``content`` (version ``version``), or ``None``.

    ``previous`` is the content of the version the schedule was last reconciled with,
    which ``actWithoutAsking`` is narrowed against; without it the exemptions are left.
    """
    if not needs_sync(schedule, version):
        return None
    plan = SyncPlan(version=version)
    target = blueprint_schedule_by_id(content, schedule.blueprint_schedule_id)
    if target is None:
        # The blueprint dropped it (or it predates ids): it stays as the user has it and
        # never follows another schedule's text.
        plan.detach = follows_blueprint(schedule)
        return plan

    new_prompt = target.get("promptText") or ""
    if _text_behind(schedule.prompt_text, schedule.blueprint_prompt_hash, schedule.blueprint_prompt_version, version):
        if new_prompt and text_hash(new_prompt) != text_hash(schedule.prompt_text):
            plan.prompt_text = new_prompt
        plan.prompt_hash = text_hash(new_prompt)
    elif schedule.blueprint_prompt_hash is not None and text_hash(schedule.prompt_text) != schedule.blueprint_prompt_hash:
        plan.kept.append("promptText")

    new_instructions = content.get("standingInstructions") or ""
    if _text_behind(
        schedule.standing_instructions,
        schedule.blueprint_instructions_hash,
        schedule.blueprint_instructions_version,
        version,
    ):
        if text_hash(new_instructions) != text_hash(schedule.standing_instructions):
            plan.standing_instructions = new_instructions
        plan.instructions_hash = text_hash(new_instructions)
    elif schedule.blueprint_instructions_hash is not None and (
        text_hash(schedule.standing_instructions) != schedule.blueprint_instructions_hash
    ):
        plan.kept.append("standingInstructions")

    before = blueprint_schedule_by_id(previous or {}, schedule.blueprint_schedule_id)
    if before is not None and int(schedule.blueprint_version or 0) < version:
        removed = set(before.get("actWithoutAsking") or []) - set(target.get("actWithoutAsking") or [])
        current = list(schedule.act_without_asking or [])
        narrowed = [e for e in current if e not in removed]
        if narrowed != current:
            plan.act_without_asking = narrowed
    return plan


def apply_sync(schedule: ScheduledPrompt, plan: SyncPlan) -> bool:
    """Write ``plan`` while the schedule still has what it was read with. Blocking.

    ``False`` when the condition failed (the user edited it, another adopter synced it,
    or it was deleted): nothing is written, and the next read tries again.
    """
    from apis.shared.scheduled_prompts.service import schedules_table

    names = {"#bv": "blueprintVersion"}
    values: Dict[str, Any] = {":v": plan.version, ":seenP": schedule.prompt_text}
    sets = ["#bv = :v"]
    removes: List[str] = []
    if plan.prompt_text is not None:
        sets.append("promptText = :p")
        values[":p"] = plan.prompt_text
    if plan.prompt_hash is not None:
        sets += ["blueprintPromptHash = :ph", "blueprintPromptVersion = :v"]
        values[":ph"] = plan.prompt_hash
    if plan.standing_instructions is not None:
        if plan.standing_instructions:
            sets.append("standingInstructions = :si")
            values[":si"] = plan.standing_instructions
        else:
            removes.append("standingInstructions")
    if plan.instructions_hash is not None:
        sets += ["blueprintInstructionsHash = :ih", "blueprintInstructionsVersion = :v"]
        values[":ih"] = plan.instructions_hash
    if plan.act_without_asking is not None:
        if plan.act_without_asking:
            sets.append("actWithoutAsking = :aw")
            values[":aw"] = plan.act_without_asking
        else:
            removes.append("actWithoutAsking")
    if plan.detach:
        removes += [
            "blueprintPromptHash",
            "blueprintPromptVersion",
            "blueprintInstructionsHash",
            "blueprintInstructionsVersion",
        ]

    if schedule.blueprint_version is None:
        condition = "attribute_not_exists(#bv)"
    else:
        condition = "#bv = :seenV"
        values[":seenV"] = int(schedule.blueprint_version)
    condition += " AND promptText = :seenP"
    for attr, seen, key in (
        ("standingInstructions", schedule.standing_instructions, ":seenI"),
        ("actWithoutAsking", schedule.act_without_asking, ":seenA"),
        ("blueprintPromptHash", schedule.blueprint_prompt_hash, ":seenPH"),
        ("blueprintInstructionsHash", schedule.blueprint_instructions_hash, ":seenIH"),
    ):
        if seen:
            condition += f" AND {attr} = {key}"
            values[key] = seen
        else:
            condition += f" AND attribute_not_exists({attr})"
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    try:
        schedules_table().update_item(
            Key={"PK": f"USER#{schedule.user_id}", "SK": f"SCHEDPROMPT#{schedule.schedule_id}"},
            UpdateExpression=expression,
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    except Exception as e:
        if is_conditional_failure(e):
            return False
        raise
    return True


def synced(schedule: ScheduledPrompt, plan: SyncPlan) -> ScheduledPrompt:
    """``schedule`` as ``apply_sync`` left it."""
    update: Dict[str, Any] = {"blueprint_version": plan.version}
    if plan.prompt_text is not None:
        update["prompt_text"] = plan.prompt_text
    if plan.prompt_hash is not None:
        update.update(blueprint_prompt_hash=plan.prompt_hash, blueprint_prompt_version=plan.version)
    if plan.standing_instructions is not None:
        update["standing_instructions"] = plan.standing_instructions or None
    if plan.instructions_hash is not None:
        update.update(blueprint_instructions_hash=plan.instructions_hash, blueprint_instructions_version=plan.version)
    if plan.act_without_asking is not None:
        update["act_without_asking"] = plan.act_without_asking or None
    if plan.detach:
        update.update(
            blueprint_prompt_hash=None,
            blueprint_prompt_version=None,
            blueprint_instructions_hash=None,
            blueprint_instructions_version=None,
        )
    return schedule.model_copy(update=update)


def sync_schedules(copy_item: Dict[str, Any], schedules: List[ScheduledPrompt]) -> List[ScheduledPrompt]:
    """Bring each of ``schedules`` to the copy's version. Blocking.

    Reads the copy's version only when a schedule has something to take from it, and each
    older version a schedule was reconciled with at most once. Returns the schedules as
    they now are; one whose write lost is returned as it was read.
    """
    if copy_item.get("kind") != PERSONAL_KIND or not copy_item.get("blueprintId"):
        return schedules
    blueprint_id = str(copy_item["blueprintId"])
    version = int(copy_item.get("blueprintVersion") or 0)
    if not any(needs_sync(s, version) for s in schedules):
        return schedules
    contents: Dict[int, Optional[Dict[str, Any]]] = {}

    def content_of(n: int) -> Optional[Dict[str, Any]]:
        if n not in contents:
            item = read_version_item(blueprint_id, n) if n > 0 else None
            contents[n] = (item or {}).get("content") if item is not None else None
        return contents[n]

    content = content_of(version)
    if content is None:
        return schedules
    out: List[ScheduledPrompt] = []
    for schedule in schedules:
        if not needs_sync(schedule, version):
            out.append(schedule)
            continue
        reconciled = int(schedule.blueprint_version or 0)
        previous = content_of(reconciled) if reconciled < version else None
        plan = plan_sync(schedule, version, content, previous)
        if plan is None or not apply_sync(schedule, plan):
            out.append(schedule)
            continue
        logger.info(
            "Personal assistant schedule followed its blueprint",
            extra={
                "event": "personal_assistant_schedule_synced",
                "schedule_id": schedule.schedule_id,
                "assistant_id": copy_item.get("assistantId"),
                "from_version": schedule.blueprint_version,
                "to_version": version,
                "changed_text": plan.changes_text,
                "narrowed_exemptions": plan.act_without_asking is not None,
                "detached": plan.detach,
                "kept": plan.kept,
            },
        )
        out.append(synced(schedule, plan))
    return out


async def sync_before_run(schedule: ScheduledPrompt, copy_item: Optional[Dict[str, Any]]) -> ScheduledPrompt:
    """The worker's sync of the schedule it is about to run (§7). Never raises.

    A run on the schedule's old text is still a correct run, so a failure is logged and
    the run goes ahead as it was.
    """
    import asyncio

    if not copy_item or schedule.blueprint_schedule_role is None:
        return schedule
    try:
        return (await asyncio.to_thread(sync_schedules, copy_item, [schedule]))[0]
    except Exception:
        logger.warning(
            "Personal assistant schedule sync before a run failed; running on its current text",
            extra={"event": "personal_assistant_schedule_sync_failed", "schedule_id": schedule.schedule_id},
            exc_info=True,
        )
        return schedule
