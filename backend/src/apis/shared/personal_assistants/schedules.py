"""A personal assistant's schedules (personal-assistants §4.4 step 4, §7).

Setup creates each of the blueprint's schedules as the user's own **personal** watch
schedule on the copy: no project, ``postToThread``, no ``enabledTools`` snapshot (a run
of the copy uses the copy's bindings), the blueprint's budget, run window and switches.
Every one carries a link to the blueprint schedule it came from:

* ``blueprintScheduleRole`` and ``blueprintScheduleSlot``: the role (``brief`` or
  ``watch``) and its place among that role's schedules in the version, so a later
  version's schedule for the same place can be found (a blueprint may have several
  watch schedules);
* ``blueprintVersion``: the version the schedule last followed;
* ``blueprintPromptHash`` and ``blueprintInstructionsHash``: hashes of the
  ``promptText`` and ``standingInstructions`` that version gave it.

When the copy is on a newer version than a schedule, the schedule **syncs**: a text that
still hashes to what the blueprint gave is replaced with the new version's, and a text
that doesn't is the user's edit and is kept (§7). The two texts are judged apart, so
editing the standing instructions never stops the prompt from following the blueprint.
Each sync is one conditional ``UpdateItem`` on the schedule's version and the texts it
read, so a user's edit that lands between the read and the write wins, and a lost or
failed sync leaves ``blueprintVersion`` behind to be retried on the next read. A version
that no longer has a schedule in that place moves the version and changes nothing else.

Both adopters sync: app-api's ``GET``/``PATCH /assistant`` syncs every schedule of the
copy, and the scheduled-runs worker syncs the schedule it is about to run, after
``adopt_before_run``, so this run already uses the new text. Neither path is a turn.

Standard library, ``boto3`` and ``scheduled_prompts`` only, because the scheduled-runs
image bundles no Agent model (``tests/supply_chain/test_lambda_image_imports.py``).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from apis.shared.scheduled_prompts.models import ActiveHours, ScheduledPrompt

from .adoption import PERSONAL_KIND, is_conditional_failure, read_version_item

logger = logging.getLogger(__name__)

#: A weekly blueprint schedule that names no weekday runs on Monday.
DEFAULT_WEEKDAY = 0

_ROLE_LABELS = {"brief": "brief", "watch": "check-in"}


def text_hash(text: Optional[str]) -> str:
    """The hash a schedule keeps of a text the blueprint gave it. ``None`` and ``""`` agree."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _int(value: Any) -> Optional[int]:
    return None if value is None else int(value)


def blueprint_slots(content: Dict[str, Any]) -> List[Tuple[str, int, Dict[str, Any]]]:
    """``(role, slot, schedule)`` for each of a version's schedules, in the version's order.

    ``slot`` counts that role's schedules before this one, so the second watch schedule is
    ``("watch", 1, …)`` whatever comes between them.
    """
    seen: Dict[str, int] = {}
    slots: List[Tuple[str, int, Dict[str, Any]]] = []
    for schedule in content.get("schedules") or []:
        role = str(schedule.get("role") or "watch")
        slot = seen.get(role, 0)
        seen[role] = slot + 1
        slots.append((role, slot, schedule))
    return slots


def blueprint_schedule_for(content: Dict[str, Any], role: Optional[str], slot: Optional[int]) -> Optional[Dict[str, Any]]:
    """The version's schedule in ``(role, slot)``, or ``None`` if it has none there."""
    for r, s, schedule in blueprint_slots(content):
        if r == role and s == int(slot or 0):
            return schedule
    return None


def schedule_label(assistant_name: str, role: str, slot: int) -> str:
    """``"Ada: brief"``, ``"Ada: check-in"``, ``"Ada: check-in 2"``: the assistant's name first (§7)."""
    label = _ROLE_LABELS.get(role, role)
    if slot:
        label = f"{label} {slot + 1}"
    return f"{(assistant_name or 'Assistant').strip()}: {label}"[:200]


def setup_schedule_args(
    version_item: Dict[str, Any],
    *,
    assistant_id: str,
    assistant_name: str,
    timezone_name: str,
    brief_hour: Optional[int] = None,
    default_budget: Optional[Decimal] = None,
) -> List[Dict[str, Any]]:
    """``create_scheduled_prompt`` keyword arguments for each of a version's schedules.

    Pure. The caller adds the user's id and email. ``brief_hour`` is the hour the user
    chose for the brief, which replaces the blueprint's on a brief with a time of day.
    ``default_budget`` fills in a budget the blueprint left out on a schedule that needs
    one (it can't, since the blueprint model refuses it, but a version is data).
    """
    from apis.shared.scheduled_prompts.budget import requires_budget
    from apis.shared.scheduled_prompts.service import interval_to_minutes

    content = version_item.get("content") or {}
    version = int(version_item["version"])
    instructions = content.get("standingInstructions") or None
    out: List[Dict[str, Any]] = []
    for role, slot, s in blueprint_slots(content):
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
        prompt_text = s.get("promptText") or ""
        out.append(
            {
                "label": schedule_label(assistant_name, role, slot),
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
                "act_without_asking": list(s.get("actWithoutAsking") or []) or None,
                "standing_instructions": instructions,
                "include_held": bool(s.get("includeHeld")) and role == "brief",
                "post_to_thread": True,
                "active_hours": ActiveHours.model_validate(window) if window else None,
                "blueprint_link": {
                    "blueprintScheduleRole": role,
                    "blueprintScheduleSlot": slot,
                    "blueprintVersion": version,
                    "blueprintPromptHash": text_hash(prompt_text),
                    "blueprintInstructionsHash": text_hash(instructions),
                },
            }
        )
    return out


def copy_schedules(schedules: Iterable[ScheduledPrompt], assistant_id: str) -> List[ScheduledPrompt]:
    """The personal schedules that run ``assistant_id``, in a stable order."""
    mine = [s for s in schedules if s.assistant_id == assistant_id and not s.project_id]
    return sorted(
        mine,
        key=lambda s: (
            s.blueprint_schedule_role is None,
            s.blueprint_schedule_role or "",
            s.blueprint_schedule_slot or 0,
            s.created_at,
            s.schedule_id,
        ),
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
    #: Texts the user had edited, which the sync leaves alone.
    kept: List[str] = field(default_factory=list)

    @property
    def changes_text(self) -> bool:
        return self.prompt_text is not None or self.standing_instructions is not None


def plan_sync(schedule: ScheduledPrompt, version: int, content: Dict[str, Any]) -> Optional[SyncPlan]:
    """What ``schedule`` should take from ``content`` (version ``version``), or ``None``.

    ``None`` for a schedule with no blueprint link or already on ``version`` or later.
    """
    if schedule.blueprint_schedule_role is None or schedule.blueprint_version is None:
        return None
    if int(schedule.blueprint_version) >= version:
        return None
    plan = SyncPlan(version=version)
    target = blueprint_schedule_for(content, schedule.blueprint_schedule_role, schedule.blueprint_schedule_slot)
    if target is None:
        # The version dropped this schedule: it stays as the user has it.
        return plan

    new_prompt = target.get("promptText") or ""
    if text_hash(schedule.prompt_text) == schedule.blueprint_prompt_hash:
        if new_prompt and new_prompt != schedule.prompt_text:
            plan.prompt_text = new_prompt
        plan.prompt_hash = text_hash(new_prompt)
    else:
        plan.kept.append("promptText")

    new_instructions = content.get("standingInstructions") or ""
    if text_hash(schedule.standing_instructions) == schedule.blueprint_instructions_hash:
        if new_instructions != (schedule.standing_instructions or ""):
            plan.standing_instructions = new_instructions
        plan.instructions_hash = text_hash(new_instructions)
    else:
        plan.kept.append("standingInstructions")
    return plan


def apply_sync(schedule: ScheduledPrompt, plan: SyncPlan) -> bool:
    """Write ``plan`` while the schedule still has what it was read with. Blocking.

    ``False`` when the condition failed (the user edited it, another adopter synced it,
    or it was deleted): nothing is written, and the next read tries again.
    """
    from apis.shared.scheduled_prompts.service import _get_table

    names = {"#bv": "blueprintVersion"}
    values: Dict[str, Any] = {":v": plan.version, ":seenV": int(schedule.blueprint_version or 0), ":seenP": schedule.prompt_text}
    sets = ["#bv = :v"]
    removes: List[str] = []
    if plan.prompt_text is not None:
        sets.append("promptText = :p")
        values[":p"] = plan.prompt_text
    if plan.prompt_hash is not None:
        sets.append("blueprintPromptHash = :ph")
        values[":ph"] = plan.prompt_hash
    if plan.standing_instructions is not None:
        if plan.standing_instructions:
            sets.append("standingInstructions = :si")
            values[":si"] = plan.standing_instructions
        else:
            removes.append("standingInstructions")
    if plan.instructions_hash is not None:
        sets.append("blueprintInstructionsHash = :ih")
        values[":ih"] = plan.instructions_hash
    condition = "#bv = :seenV AND promptText = :seenP"
    if schedule.standing_instructions:
        condition += " AND standingInstructions = :seenI"
        values[":seenI"] = schedule.standing_instructions
    else:
        condition += " AND attribute_not_exists(standingInstructions)"
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    try:
        _get_table().update_item(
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
        update["blueprint_prompt_hash"] = plan.prompt_hash
    if plan.standing_instructions is not None:
        update["standing_instructions"] = plan.standing_instructions or None
    if plan.instructions_hash is not None:
        update["blueprint_instructions_hash"] = plan.instructions_hash
    return schedule.model_copy(update=update)


def sync_schedules(copy_item: Dict[str, Any], schedules: List[ScheduledPrompt]) -> List[ScheduledPrompt]:
    """Bring each of ``schedules`` to the copy's version. Blocking.

    Reads the version only when a schedule is behind. Returns the schedules as they now
    are; one whose write lost is returned as it was read.
    """
    if copy_item.get("kind") != PERSONAL_KIND or not copy_item.get("blueprintId"):
        return schedules
    version = int(copy_item.get("blueprintVersion") or 0)
    behind = [
        s for s in schedules if s.blueprint_schedule_role is not None and int(s.blueprint_version or 0) < version
    ]
    if not behind:
        return schedules
    version_item = read_version_item(str(copy_item["blueprintId"]), version)
    if version_item is None:
        return schedules
    content = version_item.get("content") or {}
    out: List[ScheduledPrompt] = []
    for schedule in schedules:
        plan = plan_sync(schedule, version, content)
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
