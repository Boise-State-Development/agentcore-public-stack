"""Which blueprint a user is offered (docs/specs/personal-assistants.md §3.2).

Assignments follow the role-pin pattern (``apis/shared/assistants/role_pins.py``):
items on the **app-roles** table, in the role's own partition,

    PK = ROLE#{roleId}, SK = PA_BLUEPRINT#{blueprintId}
    { order: int, createdAt, createdBy }

**An assignment is not a permission.** It decides what setup offers, never what a
turn may use. Like a role pin it is absent from ``AppRole``, from
``EffectivePermissions`` and from the permission merge, and it does not inherit
through ``inheritsFrom``. It lives here rather than in ``AppRoleRepository`` so
that stays a structural fact.

**One assistant per user in v1 (§12 Q1, decided).** A user whose roles carry
several blueprints is offered exactly one, by this rule:

1. Rank the user's matched roles by ``priority`` descending, then ``roleId``
   ascending: the rule the quota tier already uses (``AppRoleService._merge_permissions``).
2. The first role in that ranking with any assignment decides.
3. Within that role, the lowest ``order`` wins, then the lowest ``blueprintId``.
   ``order`` is the position the blueprint was assigned in: a new assignment goes
   after the role's existing ones, so a role keeps offering its first blueprint
   until an admin removes it.

The rule is pure (``offered_blueprint``) and pinned by
``tests/apis/shared/personal_assistants/test_assignment.py``. Resolution is live,
never materialized: there is no per-user row to backfill.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence

from boto3.dynamodb.conditions import Key

logger = logging.getLogger(__name__)

ASSIGNMENT_SK_PREFIX = "PA_BLUEPRINT#"


@dataclass(frozen=True)
class Assignment:
    role_id: str
    blueprint_id: str
    order: int


@dataclass(frozen=True)
class RoleRank:
    """What the rule needs of a role: its id and priority."""

    role_id: str
    priority: int


def rank_roles(roles: Iterable[RoleRank]) -> List[RoleRank]:
    """Highest priority first, then role id: the quota tier's tie-break."""
    return sorted(roles, key=lambda r: (-r.priority, r.role_id))


def role_order(assignments: Iterable[Assignment]) -> List[Assignment]:
    """One role's assignments in the order they are offered."""
    return sorted(assignments, key=lambda a: (a.order, a.blueprint_id))


def offered_blueprint(roles: Iterable[RoleRank], assignments: Iterable[Assignment]) -> Optional[str]:
    """The one blueprint a user with ``roles`` is offered, or ``None``.

    ``assignments`` may include other roles' items; only the user's roles count.
    """
    by_role: Dict[str, List[Assignment]] = {}
    for assignment in assignments:
        by_role.setdefault(assignment.role_id, []).append(assignment)
    for role in rank_roles(roles):
        held = by_role.get(role.role_id)
        if held:
            return role_order(held)[0].blueprint_id
    return None


def next_order(existing: Iterable[Assignment]) -> int:
    """The ``order`` a new assignment to a role gets: after every existing one."""
    orders = [a.order for a in existing]
    return (max(orders) + 1) if orders else 0


# ── reads ────────────────────────────────────────────────────────────────────


def _roles_table():
    import boto3

    table_name = os.environ.get("DYNAMODB_APP_ROLES_TABLE_NAME")
    if not table_name:
        raise RuntimeError("DYNAMODB_APP_ROLES_TABLE_NAME environment variable is required")
    return boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2")).Table(
        table_name
    )


def _to_assignment(item: dict) -> Assignment:
    return Assignment(
        role_id=str(item["PK"])[len("ROLE#"):],
        blueprint_id=str(item["SK"])[len(ASSIGNMENT_SK_PREFIX):],
        order=int(item.get("order", 0)),
    )


def list_role_assignments_sync(role_id: str) -> List[Assignment]:
    """This role's assignments, in offer order. Blocking; call via ``asyncio.to_thread``."""
    table = _roles_table()
    kwargs = {
        "KeyConditionExpression": Key("PK").eq(f"ROLE#{role_id}")
        & Key("SK").begins_with(ASSIGNMENT_SK_PREFIX)
    }
    items: List[dict] = []
    while True:
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    return role_order(_to_assignment(item) for item in items)


async def list_assignments_for_roles(role_ids: Sequence[str]) -> Dict[str, List[Assignment]]:
    """Assignments for several roles: one query per role, as ``list_pins_for_roles`` does."""
    import asyncio

    result: Dict[str, List[Assignment]] = {}
    for role_id in role_ids:
        result[role_id] = await asyncio.to_thread(list_role_assignments_sync, role_id)
    return result


async def resolve_blueprint_for_user(user) -> Optional[str]:
    """The blueprint ``user`` is offered (§3.2), or ``None``. For PA.2's ``GET /assistant``.

    Reads the user's matched roles through the permission resolver's cache, then
    one query per role. Never on the turn path.
    """
    from apis.shared.rbac.service import get_app_role_service

    service = get_app_role_service()
    permissions = await service.resolve_user_permissions(user)
    ranks: List[RoleRank] = []
    for role_id in permissions.app_roles:
        role = await service.get_role(role_id)
        if role is not None and role.enabled:
            ranks.append(RoleRank(role_id=role.role_id, priority=role.priority))
    if not ranks:
        return None
    by_role = await list_assignments_for_roles([r.role_id for r in ranks])
    return offered_blueprint(ranks, [a for items in by_role.values() for a in items])
