"""Sharing a saved workflow with people: **Can use** and **Can edit** (``workflow-designer.md`` §11.1).

A workflow is a file in a skill (D1), so a share is a grant on the **carrying skill**, written as a
row beside it in the AppRoles table, the way script reviews are:

    PK=SKILL#{skillId}  SK=WFSHARE#{email}
    GSI4PK=WFSHARE#{email}  GSI4SK=SKILL#{skillId}     (SkillOwnerIndex, overloaded: no new index)

``permission`` is ``viewer`` (Can use: list, open, preview, start) or ``editor`` (Can edit: also
save the workflow's definition). Sharing, unsharing and deleting stay the owner's, as on an Agent.

What a share reaches, and what it deliberately does not:

- **Only the workflow surfaces read it**: ``/workflows`` (list, read, write), run create from a saved
  workflow, and the Runtime's checklist step reading the skill's field sets. It is never part of
  ``resolve_accessible_skill_ids``, so a shared carrier never reaches anyone's skill picker,
  ``<available_skills>``, an Agent's bindable palette or a turn: nothing here touches the turn path
  or a cached prefix.
- **It shares none of the workflow's Agents.** Each Agent step is still judged as the person
  starting it (§11), so a recipient who can't use a step's Agent sees that step blocked.
- **A share names the owner it was made by** (``ownerId``) and counts only while that is still the
  skill's owner, and every share row is deleted with its skill. Skill ids are allocated from display
  names and can be reused after a delete, so a stale row must never open someone else's new skill.

Emails are normalised to lower case, as Agent shares are. Nothing here runs on a turn.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Iterable, List, Literal, Optional, Sequence

from apis.shared.auth.models import User
from apis.shared.blocking_io import run_blocking

logger = logging.getLogger(__name__)

SharePermission = Literal["viewer", "editor"]
WorkflowPermission = Literal["owner", "editor", "viewer"]

SHARE_PERMISSIONS: frozenset = frozenset({"viewer", "editor"})
#: The permissions that may write a workflow's definition.
EDIT_PERMISSIONS: frozenset = frozenset({"owner", "editor"})

SHARE_SK_PREFIX = "WFSHARE#"
#: The overloaded owner index: its other partitions are ``OWNER#{userId}``, so these never mix.
SHARED_WITH_INDEX = "SkillOwnerIndex"
#: How many people one workflow may be shared with, so the share list stays one Query page.
MAX_SHARES_PER_WORKFLOW = 200


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


@dataclass(frozen=True)
class WorkflowShare:
    skill_id: str
    email: str
    permission: SharePermission
    owner_id: str
    owner_name: Optional[str] = None
    created_at: Optional[str] = None

    @classmethod
    def from_item(cls, item: dict) -> Optional["WorkflowShare"]:
        email = item.get("email")
        skill_id = item.get("skillId")
        owner_id = item.get("ownerId")
        if not email or not skill_id or not owner_id:
            return None
        permission = item.get("permission")
        return cls(
            skill_id=skill_id,
            email=email,
            # An unknown stored value reads as the narrower grant, never the wider one.
            permission="editor" if permission == "editor" else "viewer",
            owner_id=owner_id,
            owner_name=item.get("ownerName") or None,
            created_at=item.get("createdAt"),
        )


def _skill_pk(skill_id: str) -> str:
    return f"SKILL#{skill_id}"


def _share_sk(email: str) -> str:
    return f"{SHARE_SK_PREFIX}{email}"


class WorkflowShareStore:
    """The share rows. Blocking boto3 calls run off the event loop through :func:`run_blocking`."""

    def __init__(self, table_name: Optional[str] = None) -> None:
        self._table_name = table_name
        self._table: Any = None

    @property
    def table(self) -> Any:
        if self._table is None:
            import boto3

            name = self._table_name or os.environ.get("DYNAMODB_APP_ROLES_TABLE_NAME", "app-roles")
            self._table = boto3.resource("dynamodb").Table(name)
        return self._table

    # --- reads ------------------------------------------------------------------------------------

    async def get(self, skill_id: str, email: str) -> Optional[WorkflowShare]:
        email = normalize_email(email)
        if not skill_id or not email:
            return None
        response = await run_blocking(self.table.get_item, Key={"PK": _skill_pk(skill_id), "SK": _share_sk(email)})
        item = response.get("Item")
        return WorkflowShare.from_item(item) if item else None

    async def list_for_skill(self, skill_id: str) -> List[WorkflowShare]:
        from boto3.dynamodb.conditions import Key

        items = await run_blocking(
            self._query_all,
            KeyConditionExpression=Key("PK").eq(_skill_pk(skill_id)) & Key("SK").begins_with(SHARE_SK_PREFIX),
        )
        shares = [WorkflowShare.from_item(item) for item in items]
        return sorted((s for s in shares if s is not None), key=lambda s: s.email)

    async def list_for_email(self, email: str) -> List[WorkflowShare]:
        """Every share naming ``email``, in no particular order (the list page sorts by title)."""
        from boto3.dynamodb.conditions import Key

        email = normalize_email(email)
        if not email:
            return []
        items = await run_blocking(
            self._query_all,
            IndexName=SHARED_WITH_INDEX,
            KeyConditionExpression=Key("GSI4PK").eq(_share_sk(email)),
        )
        shares = [WorkflowShare.from_item(item) for item in items]
        return [s for s in shares if s is not None]

    def _query_all(self, **kwargs: Any) -> List[dict]:
        items: List[dict] = []
        while True:
            response = self.table.query(**kwargs)
            items.extend(response.get("Items", []))
            last = response.get("LastEvaluatedKey")
            if not last:
                return items
            kwargs["ExclusiveStartKey"] = last

    # --- writes -----------------------------------------------------------------------------------

    async def put_many(
        self,
        skill_id: str,
        emails: Iterable[str],
        permission: SharePermission,
        *,
        owner: User,
    ) -> None:
        """Share with each email at ``permission``; an existing share is overwritten with it."""
        if permission not in SHARE_PERMISSIONS:
            raise ValueError(f"Unknown permission '{permission}'")
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            {
                "PK": _skill_pk(skill_id),
                "SK": _share_sk(email),
                "GSI4PK": _share_sk(email),
                "GSI4SK": _skill_pk(skill_id),
                "skillId": skill_id,
                "email": email,
                "permission": permission,
                "ownerId": owner.user_id,
                "createdAt": now,
                **({"ownerName": owner.name} if getattr(owner, "name", None) else {}),
            }
            for email in emails
        ]

        def write() -> None:
            with self.table.batch_writer() as batch:
                for row in rows:
                    batch.put_item(Item=row)

        await run_blocking(write)

    async def set_permission(self, skill_id: str, email: str, permission: SharePermission) -> bool:
        """Change one existing share. ``False`` when there is no share for that email."""
        from botocore.exceptions import ClientError

        if permission not in SHARE_PERMISSIONS:
            raise ValueError(f"Unknown permission '{permission}'")
        try:
            await run_blocking(
                self.table.update_item,
                Key={"PK": _skill_pk(skill_id), "SK": _share_sk(normalize_email(email))},
                UpdateExpression="SET #p = :p",
                ExpressionAttributeNames={"#p": "permission"},
                ExpressionAttributeValues={":p": permission},
                ConditionExpression="attribute_exists(PK)",
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
        return True

    async def delete_many(self, skill_id: str, emails: Iterable[str]) -> None:
        keys = [{"PK": _skill_pk(skill_id), "SK": _share_sk(normalize_email(e))} for e in emails if normalize_email(e)]

        def delete() -> None:
            with self.table.batch_writer() as batch:
                for key in keys:
                    batch.delete_item(Key=key)

        await run_blocking(delete)

    async def delete_all_for_skill(self, skill_id: str) -> int:
        """Remove every share on a skill (its delete). Returns how many rows went."""
        shares = await self.list_for_skill(skill_id)
        await self.delete_many(skill_id, (s.email for s in shares))
        return len(shares)


_store: Optional[WorkflowShareStore] = None


def get_workflow_share_store() -> WorkflowShareStore:
    global _store
    if _store is None:
        _store = WorkflowShareStore()
    return _store


def _reset_for_tests() -> None:
    global _store
    _store = None


# --- The one access rule --------------------------------------------------------------------------


def _is_active(skill: Any) -> bool:
    from apis.shared.skills.models import SkillStatus

    return str(getattr(skill.status, "value", skill.status)) == SkillStatus.ACTIVE.value


def share_counts_for(share: Optional[WorkflowShare], skill: Any) -> bool:
    """A share grants only while the person who made it still owns the skill (see the module note)."""
    return share is not None and share.owner_id == skill.owner_id


async def workflow_skill_permission(
    skill: Any,
    user: User,
    *,
    accessible: Optional[Callable[[User], Awaitable[Sequence[str]]]] = None,
    store: Optional[WorkflowShareStore] = None,
) -> Optional[WorkflowPermission]:
    """What ``user`` may do with the workflows in ``skill``: ``owner``, ``editor``, ``viewer`` or ``None``.

    The owner first, from the row. Then, for an ACTIVE skill only, a person share (one GetItem),
    and then a role grant (``resolve_accessible_skill_ids``, passed as ``accessible`` so the sheet
    module's own binding is the one used), which is a use grant. A share read that fails is
    logged and treated as no share, so an outage never widens access.
    """
    if skill is None:
        return None
    if skill.owner_id == user.user_id:
        return "owner"
    if not _is_active(skill):
        return None
    try:
        share = await (store or get_workflow_share_store()).get(skill.skill_id, user.email)
    except Exception:  # noqa: BLE001 - no share is the safe reading of a failed one
        logger.warning("Workflow sharing: a share lookup failed", exc_info=True)
        share = None
    if share_counts_for(share, skill):
        return share.permission  # type: ignore[union-attr]
    if accessible is None:
        from apis.shared.skills.access import resolve_accessible_skill_ids

        accessible = resolve_accessible_skill_ids
    if skill.skill_id in set(await accessible(user)):
        return "viewer"
    return None


__all__ = [
    "EDIT_PERMISSIONS",
    "MAX_SHARES_PER_WORKFLOW",
    "SHARE_PERMISSIONS",
    "SharePermission",
    "WorkflowPermission",
    "WorkflowShare",
    "WorkflowShareStore",
    "get_workflow_share_store",
    "normalize_email",
    "share_counts_for",
    "workflow_skill_permission",
]
