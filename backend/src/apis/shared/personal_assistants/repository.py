"""DynamoDB storage for blueprints (docs/specs/personal-assistants.md §3.1).

Blueprints live in the existing **agent-templates** table under ``BLUEPRINT#``
(the template catalog's own scan reads only ``TEMPLATE#``, so the public picker
never lists one), and their role assignments on the **app-roles** table
(``assignment.py``). No new table, index or IAM grant.

Two writes are transactions:

* **Publish** puts ``VERSION#{n}`` (never overwriting one) and moves the
  ``METADATA`` pointer from ``n - 1`` to ``n``, so two admins publishing at
  once can't both claim the same number.
* **Assign** puts and deletes the role items and rewrites the ``roles``
  projection on ``METADATA`` in one ``TransactWriteItems`` spanning both
  tables, so the page and resolution never disagree about who is assigned.

All methods block; the service calls them through ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from apis.shared.timestamps import utc_now_iso

from .assignment import ASSIGNMENT_SK_PREFIX
from .models import (
    BLUEPRINT_PK_PREFIX,
    METADATA_SK,
    VERSION_SK_PREFIX,
    Blueprint,
    BlueprintContent,
    BlueprintVersion,
)

logger = logging.getLogger(__name__)

# DynamoDB's limit on one TransactWriteItems call.
MAX_TRANSACTION_ITEMS = 100


class BlueprintConflict(Exception):
    """A conditional write lost: the blueprint changed underneath the caller."""


def _pk(blueprint_id: str) -> str:
    return f"{BLUEPRINT_PK_PREFIX}{blueprint_id}"


def _version_sk(version: int) -> str:
    # Zero-padded so the sort key orders versions numerically.
    return f"{VERSION_SK_PREFIX}{version:06d}"


def _is_conditional_failure(error: ClientError) -> bool:
    code = error.response.get("Error", {}).get("Code")
    return code in ("ConditionalCheckFailedException", "TransactionCanceledException")


class BlueprintRepository:
    def __init__(
        self,
        templates_table_name: Optional[str] = None,
        roles_table_name: Optional[str] = None,
        region: Optional[str] = None,
    ):
        self._templates_table_name = templates_table_name or os.environ.get(
            "DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", ""
        )
        self._roles_table_name = roles_table_name or os.environ.get("DYNAMODB_APP_ROLES_TABLE_NAME", "")
        region = region or os.environ.get("AWS_REGION", "us-west-2")
        if not self._templates_table_name or not self._roles_table_name:
            raise RuntimeError(
                "DYNAMODB_AGENT_TEMPLATES_TABLE_NAME and DYNAMODB_APP_ROLES_TABLE_NAME are required"
            )
        resource = boto3.resource("dynamodb", region_name=region)
        self._table = resource.Table(self._templates_table_name)
        # The resource's client serializes plain Python values itself (boto3's
        # transformation layer), so transaction items are written unserialized.
        self._client = resource.meta.client

    # ── reads ────────────────────────────────────────────────────────────────

    def get(self, blueprint_id: str) -> Optional[Blueprint]:
        item = self._table.get_item(Key={"PK": _pk(blueprint_id), "SK": METADATA_SK}).get("Item")
        return Blueprint.from_item(item) if item else None

    def list(self) -> List[Blueprint]:
        """Every blueprint. A scan, as the template catalog does: an institution has a handful."""
        kwargs: Dict[str, Any] = {
            "FilterExpression": Attr("PK").begins_with(BLUEPRINT_PK_PREFIX) & Attr("SK").eq(METADATA_SK)
        }
        items: List[dict] = []
        while True:
            response = self._table.scan(**kwargs)
            items.extend(response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                break
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        blueprints = [Blueprint.from_item(item) for item in items]
        blueprints.sort(key=lambda b: (b.name.lower(), b.blueprint_id))
        return blueprints

    def get_version(self, blueprint_id: str, version: int) -> Optional[BlueprintVersion]:
        item = self._table.get_item(Key={"PK": _pk(blueprint_id), "SK": _version_sk(version)}).get("Item")
        return BlueprintVersion.from_item(item) if item else None

    def list_versions(self, blueprint_id: str) -> List[BlueprintVersion]:
        """Newest first."""
        kwargs: Dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(_pk(blueprint_id))
            & Key("SK").begins_with(VERSION_SK_PREFIX),
            "ScanIndexForward": False,
        }
        items: List[dict] = []
        while True:
            response = self._table.query(**kwargs)
            items.extend(response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                break
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        return [BlueprintVersion.from_item(item) for item in items]

    # ── writes ───────────────────────────────────────────────────────────────

    def create(self, blueprint_id: str, content: BlueprintContent, actor_id: str) -> Blueprint:
        now = utc_now_iso()
        item = {
            "PK": _pk(blueprint_id),
            "SK": METADATA_SK,
            "name": content.name,
            "emoji": content.emoji,
            "status": "draft",
            "latestVersion": 0,
            "roles": [],
            "draft": content.to_item(),
            "createdAt": now,
            "createdBy": actor_id,
            "updatedAt": now,
            "updatedBy": actor_id,
        }
        try:
            self._table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as e:
            if _is_conditional_failure(e):
                raise BlueprintConflict("Blueprint already exists") from e
            raise
        return Blueprint.from_item(item)

    def save_draft(self, blueprint_id: str, content: BlueprintContent, actor_id: str) -> Blueprint:
        """Replace the draft. The live version and the assignments are untouched."""
        try:
            response = self._table.update_item(
                Key={"PK": _pk(blueprint_id), "SK": METADATA_SK},
                UpdateExpression="SET draft = :d, updatedAt = :now, updatedBy = :by",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":d": content.to_item(), ":now": utc_now_iso(), ":by": actor_id},
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if _is_conditional_failure(e):
                raise BlueprintConflict("Blueprint not found") from e
            raise
        return Blueprint.from_item(response["Attributes"])

    def publish(
        self,
        blueprint_id: str,
        content: BlueprintContent,
        version: int,
        actor_id: str,
        actor_email: str,
        model_provider: Optional[str] = None,
    ) -> BlueprintVersion:
        """Write ``VERSION#{version}`` and move the pointer from ``version - 1``.

        The display ``name`` and ``emoji`` on ``METADATA`` follow the published
        version, so the list shows what users are offered, not the draft.

        ``model_provider`` is the catalog row's provider for ``content.modelId``, kept
        beside the content (never in it, so it is not part of the content hash). A copy
        carries it in its ``modelConfig`` (PA.2), and adoption in the scheduled-runs
        worker, which can't read the model catalog, takes it from here.
        """
        now = utc_now_iso()
        version_item = {
            "PK": _pk(blueprint_id),
            "SK": _version_sk(version),
            "version": version,
            "content": content.to_item(),
            "publishedAt": now,
            "publishedBy": actor_id,
            "publishedByEmail": actor_email,
        }
        if model_provider:
            version_item["modelProvider"] = model_provider
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._templates_table_name,
                            "Item": (version_item),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._templates_table_name,
                            "Key": ({"PK": _pk(blueprint_id), "SK": METADATA_SK}),
                            "UpdateExpression": (
                                "SET latestVersion = :v, #status = :published, #name = :name, "
                                "emoji = :emoji, publishedAt = :now, publishedBy = :by, "
                                "updatedAt = :now, updatedBy = :by"
                            ),
                            "ConditionExpression": "attribute_exists(PK) AND latestVersion = :prev",
                            "ExpressionAttributeNames": {"#status": "status", "#name": "name"},
                            "ExpressionAttributeValues": (
                                {
                                    ":v": version,
                                    ":prev": version - 1,
                                    ":published": "published",
                                    ":name": content.name,
                                    ":emoji": content.emoji,
                                    ":now": now,
                                    ":by": actor_id,
                                }
                            ),
                        }
                    },
                ]
            )
        except ClientError as e:
            if _is_conditional_failure(e):
                raise BlueprintConflict("Another version was published first") from e
            raise
        return BlueprintVersion.from_item(version_item)

    def replace_roles(
        self,
        blueprint_id: str,
        *,
        add: Sequence[Tuple[str, int]],
        remove: Sequence[str],
        roles_after: Sequence[str],
        roles_before: Sequence[str],
        actor_id: str,
    ) -> None:
        """Assign and unassign in one transaction across both tables.

        ``roles_before`` guards the projection: if another admin changed the
        assignments since the caller read them, the whole write is refused
        rather than leaving the role items and the projection apart.
        """
        now = utc_now_iso()
        items: List[Dict[str, Any]] = []
        for role_id, order in add:
            items.append(
                {
                    "Put": {
                        "TableName": self._roles_table_name,
                        "Item": (
                            {
                                "PK": f"ROLE#{role_id}",
                                "SK": f"{ASSIGNMENT_SK_PREFIX}{blueprint_id}",
                                "order": order,
                                "createdAt": now,
                                "createdBy": actor_id,
                            }
                        ),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                }
            )
        for role_id in remove:
            items.append(
                {
                    "Delete": {
                        "TableName": self._roles_table_name,
                        "Key": (
                            {"PK": f"ROLE#{role_id}", "SK": f"{ASSIGNMENT_SK_PREFIX}{blueprint_id}"}
                        ),
                    }
                }
            )
        items.append(
            {
                "Update": {
                    "TableName": self._templates_table_name,
                    "Key": ({"PK": _pk(blueprint_id), "SK": METADATA_SK}),
                    "UpdateExpression": "SET #roles = :after, updatedAt = :now, updatedBy = :by",
                    # Only a published blueprint is offered, so only one can be assigned.
                    "ConditionExpression": "attribute_exists(PK) AND latestVersion >= :one AND #roles = :before",
                    "ExpressionAttributeNames": {"#roles": "roles"},
                    "ExpressionAttributeValues": (
                        {
                            ":after": sorted(roles_after),
                            ":before": sorted(roles_before),
                            ":now": now,
                            ":by": actor_id,
                            ":one": 1,
                        }
                    ),
                }
            }
        )
        try:
            self._client.transact_write_items(TransactItems=items)
        except ClientError as e:
            if _is_conditional_failure(e):
                raise BlueprintConflict("The assignments changed; reload and try again") from e
            raise


_repository: Optional[BlueprintRepository] = None


def get_blueprint_repository() -> BlueprintRepository:
    global _repository
    if _repository is None:
        _repository = BlueprintRepository()
    return _repository


def reset_blueprint_repository() -> None:
    """Drop the cached instance. For tests."""
    global _repository
    _repository = None
