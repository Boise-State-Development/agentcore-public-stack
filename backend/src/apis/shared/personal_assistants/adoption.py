"""A personal copy adopting its blueprint's latest version (personal-assistants §4.3).

Shared by app-api (``GET /assistant``, before answering) and the scheduled-runs
worker (before it invokes a run of the copy). Both run off the turn path, and a copy
nobody opens and no schedule runs stays on its old version, which costs nothing:
there is no fan-out job.

Adoption is **one transaction**: a conditional ``UpdateItem`` on the copy
(``blueprintVersion = :current``), so two adopters converge and the loser changes
nothing, plus the blueprint's per-version copy counts (``copiesV{n}`` on its
``METADATA`` item, read by the admin page). It rewrites ``instructions``,
``modelConfig`` and the bindings (required tools first, then the user's sources).
It never touches ``aboutUser``, the user's name for it or the memory space. A
forbidden source the user had added is removed and recorded in ``adoptionNotice``,
which the next ``GET /assistant`` shows once.

A copy last written under older source rules (``sourcesRule`` below ``SOURCES_RULE``)
is **re-checked once on its current version** by the same check, so a rule change
reaches copies nobody republishes for (PA.4: a whole server one of whose tools is
forbidden). That costs one version read and one write per such copy, once; every
later check of it is the usual ``latestVersion`` read.

Setup, ``PATCH`` and adoption agree on a source a required tool covers: all three
drop it through ``own_sources``, because the required tool is the blueprint's, not
the user's pick. The user loses nothing (the copy still binds it, as required), so
it isn't named in the notice.

Raw DynamoDB items and the standard library only (with ``materialize``), because the
scheduled-runs image bundles no Agent model (``tests/supply_chain/test_lambda_image_imports.py``).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from apis.shared.timestamps import utc_now_iso

from .materialize import (
    SOURCES_RULE,
    copies_attribute,
    copy_bindings,
    effective_required,
    materialize_instructions,
    model_config,
    own_sources,
    split_sources,
    unbound_loop_reads,
    version_tools,
)

logger = logging.getLogger(__name__)

PERSONAL_KIND = "personal"
#: ``PK = USER#{userId}``, ``SK = PERSONAL_ASSISTANT`` in the assistants table: one per user (§12 Q1).
POINTER_SK = "PERSONAL_ASSISTANT"
BLUEPRINT_PK_PREFIX = "BLUEPRINT#"
BLUEPRINT_METADATA_SK = "METADATA"
VERSION_SK_PREFIX = "VERSION#"


@dataclass
class Adoption:
    """What one adoption attempt did."""

    adopted: bool
    from_version: int
    to_version: int
    removed_sources: List[str] = field(default_factory=list)
    #: The copy's item after the attempt: the adopted one, or as it was read.
    item: Dict[str, Any] = field(default_factory=dict)


def pointer_key(user_id: str) -> Dict[str, str]:
    return {"PK": f"USER#{user_id}", "SK": POINTER_SK}


def copy_key(assistant_id: str) -> Dict[str, str]:
    return {"PK": f"AST#{assistant_id}", "SK": "METADATA"}


def blueprint_metadata_key(blueprint_id: str) -> Dict[str, str]:
    return {"PK": f"{BLUEPRINT_PK_PREFIX}{blueprint_id}", "SK": BLUEPRINT_METADATA_SK}


def version_key(blueprint_id: str, version: int) -> Dict[str, str]:
    # Zero-padded as the blueprint repository writes it.
    return {"PK": f"{BLUEPRINT_PK_PREFIX}{blueprint_id}", "SK": f"{VERSION_SK_PREFIX}{int(version):06d}"}


def dynamodb_resource():
    import boto3

    return boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-west-2"))


def assistants_table_name() -> str:
    name = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME", "")
    if not name:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")
    return name


def templates_table_name() -> str:
    name = os.environ.get("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", "")
    if not name:
        raise RuntimeError("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME environment variable is required")
    return name


def is_conditional_failure(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    code = response.get("Error", {}).get("Code")
    return code in ("ConditionalCheckFailedException", "TransactionCanceledException")


# ── reads ────────────────────────────────────────────────────────────────────


def read_copy_item(assistant_id: str) -> Optional[Dict[str, Any]]:
    """The Agent record, raw, or ``None``. Blocking."""
    table = dynamodb_resource().Table(assistants_table_name())
    return table.get_item(Key=copy_key(assistant_id), ConsistentRead=True).get("Item")


def has_memory_space(item: Optional[Dict[str, Any]]) -> bool:
    """Whether an Agent record is a personal copy with its own Memory Space (§6.1).

    Such a scope's thread notes hold no "About the user" (§6.2): the assistant saves lasting
    facts in that space itself.
    """
    return bool(item) and item.get("kind") == PERSONAL_KIND and bool(item.get("personalSpaceId"))


def assistant_name(scope: Optional[str], user_id: str) -> Optional[str]:
    """The current name of the user's personal assistant a standing thread belongs to, or ``None``.

    ``None`` for the default scope, any other Agent's thread, another user's copy, and while
    personal assistants are off. One read of the Agent record. Blocking.
    """
    from apis.shared.feature_flags import personal_assistants_enabled
    from apis.shared.threads.models import DEFAULT_SCOPE

    if not scope or scope == DEFAULT_SCOPE or not personal_assistants_enabled():
        return None
    item = read_copy_item(scope)
    if not item or item.get("kind") != PERSONAL_KIND or item.get("ownerId") != user_id:
        return None
    return str(item.get("name") or "").strip() or None


def scope_has_memory_space(scope: Optional[str]) -> bool:
    """Whether a standing thread's scope (an Agent id) is a copy with a Memory Space. Blocking.

    One read of the Agent record, for the worker's paths that haven't read it already (an inbox
    resume, a task card's result); a scheduled run passes what it read before the run instead.
    ``False`` while personal assistants are off, since no copy exists then, and for the default
    scope.
    """
    from apis.shared.feature_flags import personal_assistants_enabled

    if not scope or scope == "default" or not personal_assistants_enabled():
        return False
    return has_memory_space(read_copy_item(scope))


def read_latest_version(blueprint_id: str) -> Optional[int]:
    """The blueprint's ``latestVersion``, or ``None`` if it is gone. Blocking."""
    table = dynamodb_resource().Table(templates_table_name())
    item = table.get_item(
        Key=blueprint_metadata_key(blueprint_id),
        ProjectionExpression="latestVersion",
    ).get("Item")
    if item is None:
        return None
    return int(item.get("latestVersion") or 0)


def read_version_item(blueprint_id: str, version: int) -> Optional[Dict[str, Any]]:
    """One published version, raw. Blocking."""
    table = dynamodb_resource().Table(templates_table_name())
    return table.get_item(Key=version_key(blueprint_id, version)).get("Item")


# ── the write ────────────────────────────────────────────────────────────────


def copy_fields_for_version(
    version_item: Dict[str, Any], *, about_user: Optional[str], sources: List[str]
) -> Dict[str, Any]:
    """What a copy carries from ``version_item`` and the user's own fields (§4.1).

    ``sourcesRemoved`` lists the user's sources the version forbids, which the copy
    drops. Shared by setup, ``PATCH /assistant`` and adoption, so all three write the
    same bytes for the same inputs.
    """
    content = version_item.get("content") or {}
    blueprint_required, _recommended, forbidden = version_tools(content)
    kept, removed = split_sources(own_sources(sources, blueprint_required), forbidden)
    # The read tools of the loop sources the user connected join the required tools
    # (PA.6b, §6.4), so the brief can make the call that checks a loop.
    required, kept = effective_required(content, kept)
    bindings = copy_bindings(required, kept, forbidden)
    missing = unbound_loop_reads(content, [b["ref"] for b in bindings])
    if missing:
        logger.warning(
            "Personal assistant binds a loop source without its read call",
            extra={"event": "personal_assistant_loop_read_unbound", "read_tools": missing},
        )
    return {
        "instructions": materialize_instructions(content.get("instructions") or "", about_user),
        "modelConfig": model_config(content.get("modelId"), version_item.get("modelProvider")),
        "bindings": bindings,
        "sources": kept,
        "sourcesRemoved": removed,
    }


def _merged_notice(item: Dict[str, Any], current: int, latest: int, removed: List[str]) -> Dict[str, Any]:
    """The notice the next ``GET /assistant`` shows, folding in one it hasn't shown yet."""
    unseen = item.get("adoptionNotice") or {}
    earlier = [r for r in (unseen.get("removedSources") or []) if r not in removed]
    return {
        "fromVersion": int(unseen.get("fromVersion") or current),
        "toVersion": latest,
        "removedSources": earlier + list(removed),
        "at": utc_now_iso(),
    }


def adopt_latest_sync(item: Dict[str, Any]) -> Adoption:
    """Bring ``item`` (a copy's raw record) to its blueprint's latest version. Blocking.

    Returns without writing when the item is not a personal copy, is already current
    under the current source rules, or its blueprint or version can't be read. A lost
    race re-reads the copy, which the winner has already moved.
    """
    current = int(item.get("blueprintVersion") or 0)
    if item.get("kind") != PERSONAL_KIND or not item.get("blueprintId"):
        return Adoption(adopted=False, from_version=current, to_version=current, item=item)
    blueprint_id = str(item["blueprintId"])
    latest = read_latest_version(blueprint_id)
    if latest is None:
        return Adoption(adopted=False, from_version=current, to_version=current, item=item)
    stale_rules = int(item.get("sourcesRule") or 0) < SOURCES_RULE
    if latest <= current and not stale_rules:
        return Adoption(adopted=False, from_version=current, to_version=current, item=item)
    target = max(latest, current)
    version_item = read_version_item(blueprint_id, target)
    if version_item is None:
        logger.warning(
            "Personal assistant blueprint version missing; not adopting",
            extra={"event": "personal_assistant_version_missing", "blueprint_id": blueprint_id, "version": target},
        )
        return Adoption(adopted=False, from_version=current, to_version=current, item=item)

    fields = copy_fields_for_version(
        version_item, about_user=item.get("aboutUser"), sources=list(item.get("sources") or [])
    )
    moving = target != current
    changed = moving or fields["sources"] != list(item.get("sources") or []) or fields["bindings"] != list(
        item.get("bindings") or []
    )
    now = utc_now_iso()
    values: Dict[str, Any] = {
        ":current": current,
        ":personal": PERSONAL_KIND,
        ":rule": SOURCES_RULE,
    }
    sets = ["sourcesRule = :rule"]
    # A re-check on the same version that dropped nothing (only canonicalized or
    # de-duplicated a ref) has nothing to tell the user.
    notice = (
        _merged_notice(item, current, target, fields["sourcesRemoved"])
        if moving or fields["sourcesRemoved"]
        else None
    )
    if changed:
        values.update(
            {
                ":instructions": fields["instructions"],
                ":bindings": fields["bindings"],
                ":sources": fields["sources"],
                ":target": target,
                ":now": now,
            }
        )
        sets += [
            "instructions = :instructions",
            "#bindings = :bindings",
            "#sources = :sources",
            "blueprintVersion = :target",
            "updatedAt = :now",
        ]
    if notice is not None:
        values[":notice"] = notice
        sets.append("adoptionNotice = :notice")
    expression = "SET " + ", ".join(sets)
    if changed:
        if fields["modelConfig"] is not None:
            values[":model"] = fields["modelConfig"]
            expression += ", modelConfig = :model"
        else:
            expression += " REMOVE modelConfig"
    names = {"#kind": "kind"}
    if changed:
        names.update({"#bindings": "bindings", "#sources": "sources"})
    copy_update = {
        "TableName": assistants_table_name(),
        "Key": copy_key(str(item["assistantId"])),
        "UpdateExpression": expression,
        "ConditionExpression": "blueprintVersion = :current AND #kind = :personal",
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
    }
    transact = [{"Update": copy_update}]
    if moving:
        transact.append(
            {
                "Update": {
                    "TableName": templates_table_name(),
                    "Key": blueprint_metadata_key(blueprint_id),
                    "UpdateExpression": "ADD #to :one, #from :minus",
                    "ConditionExpression": "attribute_exists(PK)",
                    "ExpressionAttributeNames": {
                        "#to": copies_attribute(target),
                        "#from": copies_attribute(current),
                    },
                    "ExpressionAttributeValues": {":one": 1, ":minus": -1},
                }
            }
        )

    resource = dynamodb_resource()
    client = resource.meta.client
    try:
        client.transact_write_items(TransactItems=transact)
    except Exception as e:
        if not is_conditional_failure(e):
            raise
        # Another adopter (a run, another tab) moved it first; nothing to do.
        fresh = read_copy_item(str(item["assistantId"])) or item
        return Adoption(adopted=False, from_version=current, to_version=int(fresh.get("blueprintVersion") or current), item=fresh)

    adopted = dict(item)
    adopted["sourcesRule"] = SOURCES_RULE
    if not changed:
        # Re-checked under the current rules and nothing moved: only the marker is new.
        return Adoption(adopted=False, from_version=current, to_version=current, item=adopted)
    adopted.update(
        instructions=fields["instructions"],
        bindings=fields["bindings"],
        sources=fields["sources"],
        blueprintVersion=target,
        updatedAt=now,
    )
    if notice is not None:
        adopted["adoptionNotice"] = notice
    if fields["modelConfig"] is not None:
        adopted["modelConfig"] = fields["modelConfig"]
    else:
        adopted.pop("modelConfig", None)
    logger.info(
        "Personal assistant adopted a blueprint version",
        extra={
            "event": "personal_assistant_adopted",
            "assistant_id": item.get("assistantId"),
            "blueprint_id": blueprint_id,
            "from_version": current,
            "to_version": target,
            "removed_sources": len(fields["sourcesRemoved"]),
        },
    )
    return Adoption(
        adopted=True,
        from_version=current,
        to_version=target,
        removed_sources=fields["sourcesRemoved"],
        item=adopted,
    )


async def adopt_before_run(assistant_id: Optional[str]) -> Optional[Adoption]:
    """The scheduled-runs worker's check before it invokes a run of ``assistant_id`` (§4.3).

    ``None`` when the Agent is not a personal copy. Never raises: a run of a copy on its
    old version is still a correct run, so an adoption that fails is logged and the run
    goes ahead.
    """
    import asyncio

    if not assistant_id:
        return None
    try:
        item = await asyncio.to_thread(read_copy_item, assistant_id)
        if not item or item.get("kind") != PERSONAL_KIND:
            return None
        return await asyncio.to_thread(adopt_latest_sync, item)
    except Exception:
        logger.warning(
            "Personal assistant adoption before a run failed; running on the current version",
            extra={"event": "personal_assistant_adoption_failed", "assistant_id": assistant_id},
            exc_info=True,
        )
        return None
