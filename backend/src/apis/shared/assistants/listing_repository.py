"""Persistence for the Agent Marketplace ``listing`` block and the sparse GSI5 keys.

This is deliberately a *separate* write path from ``service.update_assistant``, for two
reasons that both bite if ignored:

1. **The generic update cannot own the directory keys.** ``Assistant`` is ``extra="allow"``
   and reads hydrate straight from the raw DynamoDB item, so ``GSI_PK``/``GSI2_SK``/… come
   back as extra model fields and ``_update_assistant_cloud`` re-writes every attribute
   not in its ``immutable_fields`` set. GSI5 is listed there precisely so a routine author
   edit can never resurrect a directory key on a delisted agent. Only this module writes
   them.
2. **Admin edits are not owner edits.** ``update_assistant`` gates on
   ``get_assistant(id, owner_id)``, an ownership check a reviewer fails by definition
   (D13 exists so an admin can fix a tagline without the author). The authorization for
   these writes lives in the service layer, not in an ownership check here.

⚠️ **The store index no longer lives on the Agent row.** It moved to the published
``VERSION#`` item (``version_repository.set_version_index``), because keeping it here meant
the browse query answered from the same record the author edits — an approved listing could
serve rewritten instructions. ``write_listing`` now unconditionally REMOVEs the GSI5
attributes, so the only way onto the shelf is a promoted snapshot. Reason 1 above still
holds and matters more than ever: the generic update path must never resurrect a key here.
"""

import base64
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from .models import AgentListing
from .serialization import from_ddb, to_ddb_safe
from apis.shared.dynamo_errors import is_missing_index_error, log_missing_index

logger = logging.getLogger(__name__)

# Attributes this module owns. Nothing else writes them.
_GSI5_ATTRS = ("GSI5_PK", "GSI5_SK")

# GSI5. Named once so the query and the "it isn't there" log cannot drift apart.
_STORE_INDEX = "AgentDirectoryIndex"


def _table():
    """Bind the assistants table, or raise if the environment is not configured."""
    import boto3

    table_name = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not table_name:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")
    return boto3.resource("dynamodb").Table(table_name)


def _key(agent_id: str) -> Dict[str, str]:
    return {"PK": f"AST#{agent_id}", "SK": "METADATA"}


async def write_listing(
    agent_id: str,
    listing: AgentListing,
    created_at: str,
    *,
    tagline: Optional[str] = None,
    icon_key: Optional[str] = None,
    name: Optional[str] = None,
    updated_at: Optional[str] = None,
    visibility: Optional[str] = None,
) -> None:
    """Persist a listing block and reconcile the sparse directory keys in one write.

    ``created_at`` is the Agent's own creation timestamp — it is the GSI5 sort key, which
    is why browse is newest-first. The optional presentation fields let an admin D13 edit
    ride along in the same call rather than racing a second update.

    ``visibility`` rides along for the same reason, and for one more: publishing an Agent
    the author has just consented to make public must not be able to half-happen. Two
    writes could leave it listed but unreachable — precisely the state this whole gate
    exists to prevent — so the widening and the listing land together or not at all.

    Raises ``ValueError`` (via the conditional check) if the agent no longer exists.
    """
    from botocore.exceptions import ClientError

    set_parts = ["listing = :listing"]
    values: Dict[str, Any] = {
        ":listing": to_ddb_safe(listing.model_dump(by_alias=True, exclude_none=True))
    }
    names: Dict[str, str] = {}
    remove_parts = []

    if updated_at is not None:
        set_parts.append("updatedAt = :updated_at")
        values[":updated_at"] = updated_at

    if tagline is not None:
        set_parts.append("tagline = :tagline")
        values[":tagline"] = tagline
    if icon_key is not None:
        set_parts.append("iconKey = :icon_key")
        values[":icon_key"] = icon_key
    if name is not None:
        # ``name`` is a DynamoDB reserved word.
        set_parts.append("#name = :name")
        names["#name"] = "name"
        values[":name"] = name
    if visibility is not None:
        set_parts.append("visibility = :visibility")
        values[":visibility"] = visibility

    # The store index no longer lives here. It moved to the published ``VERSION#`` row
    # (``version_repository.set_version_index``) so the browse query reads an immutable
    # snapshot rather than the record the author edits. REMOVE is unconditional and
    # permanent: any key still on an Agent row is a leftover from before that move, and
    # leaving one would keep the *draft* answerable by the store query — the exact failure
    # the whole feature exists to close.
    remove_parts.extend(_GSI5_ATTRS)

    expression = "SET " + ", ".join(set_parts)
    if remove_parts:
        expression += " REMOVE " + ", ".join(remove_parts)

    params: Dict[str, Any] = {
        "Key": _key(agent_id),
        "UpdateExpression": expression,
        "ExpressionAttributeValues": values,
        "ConditionExpression": "attribute_exists(PK)",
        "ReturnValues": "NONE",
    }
    if names:
        params["ExpressionAttributeNames"] = names

    try:
        _table().update_item(**params)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise ValueError(f"Agent not found: {agent_id}") from e
        logger.error(f"Failed to write listing for {agent_id}: {e}")
        raise

    logger.info(f"📇 Listing for {agent_id} → {listing.state}")


async def clear_listing(agent_id: str) -> None:
    """Remove the listing block and the directory keys entirely.

    Only for an agent whose listing should return to "never submitted". Not used by the
    author's unpublish path — that moves to ``private``, which is a different thing: a
    record that *has* been through review and carries its history.
    """
    from botocore.exceptions import ClientError

    try:
        _table().update_item(
            Key=_key(agent_id),
            UpdateExpression="REMOVE listing, " + ", ".join(_GSI5_ATTRS),
            ConditionExpression="attribute_exists(PK)",
            ReturnValues="NONE",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise ValueError(f"Agent not found: {agent_id}") from e
        logger.error(f"Failed to clear listing for {agent_id}: {e}")
        raise


async def write_icon_key(agent_id: str, icon_key: Optional[str], *, updated_at: str) -> None:
    """Set — or clear — the Agent record's ``iconKey`` (D5, Phase 4).

    A direct attribute write rather than a ``service.update_assistant`` call, for two
    reasons:

    1. **Clearing has to REMOVE.** ``_update_assistant_cloud`` builds a SET-only
       expression from ``model_dump(exclude_none=True)``, so ``icon_key=None`` there
       means "leave it alone", never "remove it" — an author could set an icon and never
       get back to the generated fallback.
    2. **An icon is not a listing.** ``write_listing`` can carry a D13 admin edit to
       ``iconKey``, but it requires a listing block; an author may icon an agent that has
       never been submitted.

    Raises ``ValueError`` if the agent no longer exists.
    """
    from botocore.exceptions import ClientError

    values: Dict[str, Any] = {":updated_at": updated_at}
    if icon_key:
        expression = "SET iconKey = :icon_key, updatedAt = :updated_at"
        values[":icon_key"] = icon_key
    else:
        expression = "SET updatedAt = :updated_at REMOVE iconKey"

    try:
        _table().update_item(
            Key=_key(agent_id),
            UpdateExpression=expression,
            ExpressionAttributeValues=values,
            ConditionExpression="attribute_exists(PK)",
            ReturnValues="NONE",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise ValueError(f"Agent not found: {agent_id}") from e
        logger.error(f"Failed to write iconKey for {agent_id}: {e}")
        raise

    logger.info(f"🖼️ iconKey for {agent_id} → {icon_key or 'cleared'}")


async def query_store(
    category: str, *, limit: int = 50, cursor: Optional[str] = None
) -> Tuple[list, Optional[str]]:
    """Browse one category's shelf, newest first (Phase 2).

    The *only* user-facing read of the marketplace, and it is a pure GSI5 query — no
    scan, no filter, and no state check. It cannot return an unpublished agent because
    an unpublished agent has no key in this index; that is the whole point of keeping
    the index sparse rather than filtering on ``listing.state`` after the fact.

    ⚠️ **Returns ``VERSION#`` items, not Agent rows.** The keys moved to the published
    snapshot, so what comes back here is an ``AgentVersion``'s attributes. That is what
    makes the sparse-index guarantee cover *content* as well as presence: the query cannot
    return draft instructions because a draft has no row in this index at all.

    ``ScanIndexForward=False`` gives newest-first, since ``GSI5_SK`` is
    ``CREATED#{created_at}``. There is no popularity sort — the store front is the
    manual ranking lever instead (see the spec's ranking caveat).

    **An absent index degrades to an empty shelf**, on the same reasoning as a malformed
    cursor below: GSI5 can legitimately not exist yet, and this read is not important
    enough to 500 over when it doesn't. See ``apis.shared.dynamo_errors`` for the deploy
    states that produce it and for the production incident that made it worth handling.
    """
    from boto3.dynamodb.conditions import Key
    from botocore.exceptions import ClientError

    params: Dict[str, Any] = {
        "IndexName": _STORE_INDEX,
        "KeyConditionExpression": Key("GSI5_PK").eq(f"LISTED#{category}"),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if cursor:
        decoded = _decode_cursor(cursor)
        if decoded:
            params["ExclusiveStartKey"] = decoded

    try:
        response = _table().query(**params)
    except ClientError as e:
        if is_missing_index_error(e):
            log_missing_index(_STORE_INDEX, "the agent store browse")
            return [], None
        raise

    items = [from_ddb(item) for item in response.get("Items", [])]
    next_cursor = _encode_cursor(response.get("LastEvaluatedKey"))
    return items, next_cursor


def _encode_cursor(key: Optional[Dict[str, Any]]) -> Optional[str]:
    """Opaque pagination cursor over a DynamoDB LastEvaluatedKey."""
    if not key:
        return None
    return base64.urlsafe_b64encode(json.dumps(key, default=str).encode()).decode()


def _decode_cursor(cursor: str) -> Optional[Dict[str, Any]]:
    """Decode a cursor, treating anything malformed as "start from the beginning".

    A bad cursor is a client bug or a hand-edited URL, not something worth 500ing over —
    the honest degradation is the first page.
    """
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception:
        logger.warning("Ignoring malformed store cursor")
        return None


async def batch_get_agents(agent_ids: List[str]) -> Dict[str, dict]:
    """Fetch Agent records by id, keyed by id (Phase 5).

    The read behind the curated store front, which is an arbitrary set of ids rather than
    a category partition — so neither the GSI5 query nor a scan fits, and this is a
    ``BatchGetItem`` over the exact keys.

    **A missing id is simply absent from the result**: a featured Agent that was deleted
    should drop off the shelf, not error the whole page. Ordering is the caller's —
    DynamoDB returns batches unordered, and the store front's order is the admin's.

    Not used by the pin read, deliberately: pins resolve through
    ``get_assistant_with_access_check`` so that a pinned Agent is subject to exactly one
    access decision (see ``pin_service``).
    """
    if not agent_ids:
        return {}

    import boto3

    table_name = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not table_name:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    resource = boto3.resource("dynamodb")
    found: Dict[str, dict] = {}

    # De-duplicated because BatchGetItem rejects duplicate keys outright, and both callers
    # can hold one (a re-pin race, an admin pasting an id twice).
    unique_ids = list(dict.fromkeys(agent_ids))
    for start in range(0, len(unique_ids), 100):  # BatchGetItem caps at 100 keys
        keys = [_key(agent_id) for agent_id in unique_ids[start : start + 100]]
        request = {table_name: {"Keys": keys}}
        while request:
            response = resource.batch_get_item(RequestItems=request)
            for item in response.get("Responses", {}).get(table_name, []):
                parsed = from_ddb(item)
                agent_id = parsed.get("assistantId")
                if agent_id:
                    found[str(agent_id)] = parsed
            request = response.get("UnprocessedKeys") or None

    return found


def batch_get_agent_labels(agent_ids: List[str]) -> Dict[str, dict]:
    """``{id: {name, ownerName, kind}}`` for the Agents that still exist; a deleted one is absent.

    For the admin spend table, which names every Agent that ran in a month: a projected
    read, so it doesn't pull each Agent's instructions, and synchronous, so the caller
    keeps it off the event loop with ``asyncio.to_thread``.
    """
    if not agent_ids:
        return {}

    import boto3

    table_name = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
    if not table_name:
        raise RuntimeError("DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required")

    resource = boto3.resource("dynamodb")
    found: Dict[str, dict] = {}
    unique_ids = list(dict.fromkeys(agent_ids))
    for start in range(0, len(unique_ids), 100):  # BatchGetItem caps at 100 keys
        request = {table_name: {
            "Keys": [_key(agent_id) for agent_id in unique_ids[start : start + 100]],
            "ProjectionExpression": "assistantId, #name, ownerName, #kind",
            "ExpressionAttributeNames": {"#name": "name", "#kind": "kind"},
        }}
        while request:
            response = resource.batch_get_item(RequestItems=request)
            for item in response.get("Responses", {}).get(table_name, []):
                if item.get("assistantId"):
                    found[str(item["assistantId"])] = {
                        key: item[key] for key in ("name", "ownerName", "kind") if item.get(key)
                    }
            request = response.get("UnprocessedKeys") or None
    return found


async def list_by_state(state: Optional[str] = None) -> list:
    """Every agent carrying a listing block, optionally filtered to one state.

    Backs the admin Review queue and Listings tables. This is a table scan with a filter
    on ``attribute_exists(listing)`` — correct for the admin surface, where the population
    is the handful of agents anyone has ever submitted and the caller is a human clicking
    a nav item. The *user-facing* browse query is the GSI5 read (Phase 2) and never scans.
    """
    from botocore.exceptions import ClientError

    filter_expr = "attribute_exists(listing) AND SK = :sk"
    values: Dict[str, Any] = {":sk": "METADATA"}
    if state:
        filter_expr += " AND listing.#st = :state"
        values[":state"] = state

    params: Dict[str, Any] = {
        "FilterExpression": filter_expr,
        "ExpressionAttributeValues": values,
    }
    if state:
        params["ExpressionAttributeNames"] = {"#st": "state"}

    items = []
    try:
        table = _table()
        response = table.scan(**params)
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = table.scan(**params, ExclusiveStartKey=response["LastEvaluatedKey"])
            items.extend(response.get("Items", []))
    except ClientError as e:
        logger.error(f"Failed to list listings: {e}")
        raise

    return [from_ddb(item) for item in items]
