"""Storage for each user's personal assistant (personal-assistants §4.1).

The copy is an ordinary Agent record in the assistants table with ``kind:
"personal"`` (``apis.shared.assistants.service.is_personal_assistant``), next to one
pointer per user in the same table:

    PK = USER#{userId}   SK = PERSONAL_ASSISTANT   { assistantId, blueprintId, createdAt }

The pointer is how ``/assistant`` finds the caller's copy without an index, and its
conditional put is what keeps a user to one copy (§12 Q1, decided). The assistants
table's scans filter on ``SK = METADATA`` or ``KB#``, so the pointer reaches none of them.

Every write that adds, moves or removes a copy also moves the blueprint's per-version
count (``copiesV{n}`` on its ``METADATA`` item) in the same transaction, which is what
the admin page shows and the publish preview prices (§3.3).

All functions block; callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from apis.shared.timestamps import utc_now_iso

from .adoption import (
    PERSONAL_KIND,
    dynamodb_resource,
    assistants_table_name,
    blueprint_metadata_key,
    copy_key,
    is_conditional_failure,
    pointer_key,
    templates_table_name,
)
from .materialize import copies_attribute

logger = logging.getLogger(__name__)


class CopyConflict(Exception):
    """A conditional write lost: the user already has a copy, or it changed underneath."""


def read_pointer(user_id: str) -> Optional[Dict[str, Any]]:
    table = dynamodb_resource().Table(assistants_table_name())
    return table.get_item(Key=pointer_key(user_id), ConsistentRead=True).get("Item")


def create_copy(item: Dict[str, Any], *, user_id: str, blueprint_id: str, version: int) -> None:
    """Write the copy, its pointer and the blueprint's count in one transaction.

    Raises ``CopyConflict`` when the user already has a pointer (another tab's setup
    won) or the blueprint is gone.
    """
    now = utc_now_iso()
    pointer = {
        **pointer_key(user_id),
        "assistantId": item["assistantId"],
        "blueprintId": blueprint_id,
        "createdAt": now,
    }
    client = dynamodb_resource().meta.client
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": assistants_table_name(),
                        "Item": pointer,
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {
                    "Put": {
                        "TableName": assistants_table_name(),
                        "Item": item,
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {
                    "Update": {
                        "TableName": templates_table_name(),
                        "Key": blueprint_metadata_key(blueprint_id),
                        "UpdateExpression": "ADD #n :one",
                        "ConditionExpression": "attribute_exists(PK)",
                        "ExpressionAttributeNames": {"#n": copies_attribute(version)},
                        "ExpressionAttributeValues": {":one": 1},
                    }
                },
            ]
        )
    except Exception as e:
        if is_conditional_failure(e):
            raise CopyConflict("You already have an assistant") from e
        raise


def update_copy(
    assistant_id: str,
    *,
    expected_version: int,
    sets: Dict[str, Any],
    removes: Optional[List[str]] = None,
) -> None:
    """Set ``sets`` (and remove ``removes``) on the copy while it is still on ``expected_version``.

    The version condition keeps an edit from writing instructions materialized from a
    version an adopter has just replaced. Raises ``CopyConflict`` when it lost.
    """
    names: Dict[str, str] = {"#kind": "kind"}
    values: Dict[str, Any] = {":v": expected_version, ":personal": PERSONAL_KIND, ":now": utc_now_iso()}
    parts = ["#updatedAt = :now"]
    names["#updatedAt"] = "updatedAt"
    for i, (attr, value) in enumerate(sorted(sets.items())):
        names[f"#s{i}"] = attr
        values[f":s{i}"] = value
        parts.append(f"#s{i} = :s{i}")
    expression = "SET " + ", ".join(parts)
    if removes:
        removal = []
        for i, attr in enumerate(removes):
            names[f"#r{i}"] = attr
            removal.append(f"#r{i}")
        expression += " REMOVE " + ", ".join(removal)
    table = dynamodb_resource().Table(assistants_table_name())
    try:
        table.update_item(
            Key=copy_key(assistant_id),
            UpdateExpression=expression,
            ConditionExpression="blueprintVersion = :v AND #kind = :personal",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    except Exception as e:
        if is_conditional_failure(e):
            raise CopyConflict("Your assistant changed while saving; try again") from e
        raise


def copy_names_space(assistant_id: str, space_id: str) -> bool:
    """Whether the copy ``assistant_id`` exists and names ``space_id`` as its memory.

    The Memory page's delete asks this before removing an assistant's space: once no
    copy names it (a setup or delete that failed halfway), its owner may delete it.
    """
    table = dynamodb_resource().Table(assistants_table_name())
    item = table.get_item(Key=copy_key(assistant_id), ConsistentRead=True).get("Item")
    return bool(item) and item.get("kind") == PERSONAL_KIND and item.get("personalSpaceId") == space_id


def set_space(assistant_id: str, *, user_id: str, space_id: str) -> None:
    """Name the copy's Memory Space, once (§6.1). Raises ``CopyConflict`` if it already has one.

    Only for a copy set up while Memory Spaces were off; setup writes the id with the
    copy. Not conditioned on ``blueprintVersion``: an adoption never touches the space.
    """
    table = dynamodb_resource().Table(assistants_table_name())
    try:
        table.update_item(
            Key=copy_key(assistant_id),
            UpdateExpression="SET personalSpaceId = :s",
            ConditionExpression="attribute_not_exists(personalSpaceId) AND #kind = :personal AND ownerId = :owner",
            ExpressionAttributeNames={"#kind": "kind"},
            ExpressionAttributeValues={":s": space_id, ":personal": PERSONAL_KIND, ":owner": user_id},
        )
    except Exception as e:
        if is_conditional_failure(e):
            raise CopyConflict("Your assistant already has a memory") from e
        raise


def clear_notice(assistant_id: str, notice_at: Optional[str]) -> None:
    """Remove the adoption notice once shown, unless a newer adoption replaced it."""
    table = dynamodb_resource().Table(assistants_table_name())
    kwargs: Dict[str, Any] = {
        "Key": copy_key(assistant_id),
        "UpdateExpression": "REMOVE adoptionNotice",
    }
    if notice_at:
        kwargs["ConditionExpression"] = "adoptionNotice.#at = :at"
        kwargs["ExpressionAttributeNames"] = {"#at": "at"}
        kwargs["ExpressionAttributeValues"] = {":at": notice_at}
    else:
        kwargs["ConditionExpression"] = "attribute_exists(adoptionNotice)"
    try:
        table.update_item(**kwargs)
    except Exception as e:
        if not is_conditional_failure(e):
            raise


def delete_copy(*, user_id: str, assistant_id: str, blueprint_id: str, version: int) -> None:
    """Delete the pointer and the copy, and count the copy off its version, in one transaction.

    Raises ``CopyConflict`` if the pointer no longer names this copy (a second device's
    delete won).
    """
    client = dynamodb_resource().meta.client
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Delete": {
                        "TableName": assistants_table_name(),
                        "Key": pointer_key(user_id),
                        "ConditionExpression": "assistantId = :id",
                        "ExpressionAttributeValues": {":id": assistant_id},
                    }
                },
                {
                    "Delete": {
                        "TableName": assistants_table_name(),
                        "Key": copy_key(assistant_id),
                        "ConditionExpression": "#kind = :personal AND ownerId = :owner",
                        "ExpressionAttributeNames": {"#kind": "kind"},
                        "ExpressionAttributeValues": {":personal": PERSONAL_KIND, ":owner": user_id},
                    }
                },
                {
                    "Update": {
                        "TableName": templates_table_name(),
                        "Key": blueprint_metadata_key(blueprint_id),
                        "UpdateExpression": "ADD #n :minus",
                        "ConditionExpression": "attribute_exists(PK)",
                        "ExpressionAttributeNames": {"#n": copies_attribute(version)},
                        "ExpressionAttributeValues": {":minus": -1},
                    }
                },
            ]
        )
    except Exception as e:
        if is_conditional_failure(e):
            raise CopyConflict("Your assistant was already removed") from e
        raise


def delete_dangling_pointer(user_id: str, assistant_id: str) -> None:
    """Remove a pointer whose copy is gone, so the user is offered setup again."""
    table = dynamodb_resource().Table(assistants_table_name())
    try:
        table.delete_item(
            Key=pointer_key(user_id),
            ConditionExpression="assistantId = :id",
            ExpressionAttributeValues={":id": assistant_id},
        )
    except Exception as e:
        if not is_conditional_failure(e):
            raise
