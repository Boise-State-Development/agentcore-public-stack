"""KB_Record persistence for the managed knowledge base migration.

Records live in the **existing** assistants table as siblings of the assistant's
``METADATA`` row, preserving the adjacency-list convention::

    PK = AST#{assistant_id}
    SK = KB#{app_kb_id}                        # app_kb_id == assistant_id this phase
    SK = KBTOMB#{app_kb_id}                    # whole-KB tombstone
    SK = KBTOMB#{app_kb_id}#DOC#{document_id}  # per-document tombstone

Three invariants are load-bearing. Each is enforced here rather than left to
callers, because each fails silently when violated:

**1. Absence means legacy.** ``retrievalEngine`` is written *only* as
``"managed"``. Nothing here ever writes ``"s3vectors"`` onto a record that did
not already carry it. That is what makes this migration zero-backfill: every
existing knowledge base is already correct by virtue of having no opinion, and
rollback is a single attribute removal rather than a data rewrite. A backfill
that "helpfully" stamped the legacy value on 1,692 records would convert a
pointer flip into a migration of its own.

**2. Every transition is conditional.** These functions are called from a
dispatcher that fans out to concurrent workers, so a read-then-write would let
two workers both believe they won. Each transition therefore carries a DynamoDB
``ConditionExpression`` and surfaces the loss as :class:`TransitionLost` rather
than an opaque ``ClientError``.

**3. Sparse work keys are removed, not just ignored.** ``GSI7_PK``/``GSI7_SK``
exist only while a record is eligible for background work. On reaching a terminal
state they are ``REMOVE``d, so an ineligible knowledge base is invisible to the
dispatcher's query *by physics* rather than by filter. This matters more than the
usual sparse-index argument because the dispatcher creates and deletes billed AWS
resources: a missing key can only ever mean "do nothing", whereas a stale key
means "act on something nobody asked you to act on".

Import boundary
---------------
This module deliberately talks to DynamoDB through the raw table resource instead
of importing ``apis.shared.assistants``. That package's ``__init__`` imports
``rag_service``, which imports the embeddings stack at module scope; pulling it
into the migration Lambda image would blow the image-size budget. The same
constraint is why ``apis/app_api/kb_sync/records.py`` is written this way, and
this module follows it: **module-level imports are stdlib only**, and ``boto3``
is imported inside the functions that need it. ``kb_backend/__init__.py`` is
intentionally empty so importing a submodule pulls in nothing else.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

# ── Engines ──────────────────────────────────────────────────────────────────
#
# LEGACY is never persisted. It is the value `resolve_engine` returns for a
# record that carries no `retrievalEngine` attribute, which is every record that
# predates this feature.
ENGINE_LEGACY = "s3vectors"
ENGINE_MANAGED = "managed"

# ── Provisioning ─────────────────────────────────────────────────────────────
PROVISIONING = "provisioning"
ACTIVE = "active"
FAILED = "failed"
DELETING = "deleting"

# ── Migration states ─────────────────────────────────────────────────────────
SHADOW = "shadow"
VERIFY = "verify"
PROMOTE = "promote"
RETAIN = "retain"
MIGRATION_FAILED = "failed"

#: Born-managed provisioning (``MANAGED_KB_NEW_DEFAULT``). Not part of the
#: shadow→verify→promote migration at all: there is no legacy corpus to carry
#: across and nothing to verify against, because the knowledge base is managed
#: from its first document. It borrows this column purely to reuse the sparse
#: work-key queue and the worker lease — the two things that make a minutes-long
#: provision survive a crash — rather than growing a second dispatcher.
#:
#: Deliberately NOT named ``provisioning``: that string is already the
#: ``provisioningState`` value, and two attributes carrying the same word with
#: different meanings is how the wrong one gets read.
BORN_MANAGED = "born_managed"

#: The agent that owned this knowledge base was deleted, and the knowledge base
#: (data source, knowledge base, then this record) is to be torn down.
#:
#: Entered from app-api by :func:`request_teardown` when an agent or a project's
#: harness is deleted. The *deleting* is the migration worker's, because it holds
#: the provisioning grant (``bedrock:DeleteKnowledgeBase``) that app-api is
#: deliberately never given. Borrowing the work-key queue again, for the same
#: reason born-managed does: a delete that polls for minutes has to survive a
#: crash, and the queue plus the lease is what already does that.
#:
#: Not terminal. A teardown ends with the record *removed*, so there is no state
#: to arrive in, and a failed attempt stays queued: an unfinished delete is a bill.
TEARDOWN = "teardown"

#: Reserved in the enum so a stored value round-trips, but never entered in this
#: phase. Reclaiming legacy vectors is explicitly a follow-up spec; a worker that
#: found itself here would delete data this phase has promised to retain.
RECLAIM = "reclaim"

#: States that keep a record in the dispatcher's queue. Work keys are written on
#: entering one of these.
#:
#: ``BORN_MANAGED`` is here for the same reason the migration states are: it is
#: work the dispatcher must keep handing back until it reaches a terminal state.
#: Adding it here is what makes the dispatcher sweep it — ``_work_states`` derives
#: from this set rather than restating it.
WORK_ELIGIBLE_STATES = frozenset({TEARDOWN, BORN_MANAGED, SHADOW, VERIFY, PROMOTE})

#: States that take a record out of the queue for good. Work keys are removed on
#: entering one of these. ``RETAIN`` is the terminal state this phase reaches;
#: ``MIGRATION_FAILED`` is terminal too and leaves the record on legacy, which
#: keeps working.
TERMINAL_STATES = frozenset({RETAIN, MIGRATION_FAILED})

ALL_MIGRATION_STATES = frozenset(
    {TEARDOWN, BORN_MANAGED, SHADOW, VERIFY, PROMOTE, RETAIN, MIGRATION_FAILED, RECLAIM}
)


class TransitionLost(Exception):
    """A conditional write was rejected because the guard did not hold.

    Raised instead of leaking ``ConditionalCheckFailedException`` so callers can
    tell "another worker got there first, do nothing" apart from a real error.
    Losing a race is normal and must not be logged as a failure.
    """


class ReclaimNotSupported(Exception):
    """Refuses an attempt to enter ``reclaim``, which this phase never does."""


# ── Keys ─────────────────────────────────────────────────────────────────────
def kb_pk(assistant_id: str) -> str:
    return f"AST#{assistant_id}"


def kb_sk(app_kb_id: str) -> str:
    return f"KB#{app_kb_id}"


def kb_tombstone_sk(app_kb_id: str) -> str:
    return f"KBTOMB#{app_kb_id}"


def document_tombstone_sk(app_kb_id: str, document_id: str) -> str:
    return f"KBTOMB#{app_kb_id}#DOC#{document_id}"


def work_pk(state: str) -> str:
    return f"KBWORK#{state}"


def _table():
    """The assistants table, on the process-cached DynamoDB resource.

    A fresh ``boto3.resource`` per call cost ~45–55ms on its first request in the
    Runtime (a new connection pool), against ~4ms on a reused one — and a turn's
    knowledge base search reads this table on its critical path. ``AWS_REGION`` is
    passed explicitly (it is what boto3 would resolve anyway) so this shares its
    cache entry, and its warm connection, with the facade's document-status
    lookups on the same table.
    """
    from apis.shared.aws_clients import get_dynamodb_table

    return get_dynamodb_table(
        os.environ["DYNAMODB_ASSISTANTS_TABLE_NAME"], os.environ.get("AWS_REGION")
    )


# ── Model ────────────────────────────────────────────────────────────────────
@dataclass
class KbRecord:
    """A knowledge base's control-plane state.

    A dataclass rather than a Pydantic model on purpose: this module is imported
    by a size-constrained Lambda image and has no need for validation machinery
    it would then have to carry.
    """

    app_kb_id: str
    owner_user_id: str
    visibility: str = "PRIVATE"

    # Absent means legacy. Only ever ENGINE_MANAGED when present.
    retrieval_engine: Optional[str] = None

    provisioning_state: str = PROVISIONING
    aws_kb_id: Optional[str] = None
    aws_data_source_id: Optional[str] = None

    # Immutable after creation: Bedrock rejects changing either, so they are
    # recorded to make a mismatch detectable rather than mysterious.
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dimensions: int = 1024

    # Captured at creation because a corpus indexed without image extraction is
    # not comparable to one indexed with it.
    parser_config: Dict[str, Any] = field(default_factory=dict)
    image_extraction: bool = False

    stored_bytes: int = 0
    reserved_bytes: int = 0
    last_retrieved_at: Optional[str] = None

    migration_state: Optional[str] = None
    migration_generation: int = 0
    migration_lease_until: Optional[str] = None
    migration_progress: Dict[str, Any] = field(default_factory=dict)
    migration_error: Optional[str] = None

    promoted_at: Optional[str] = None
    rolled_back_at: Optional[str] = None
    retain_until: Optional[str] = None

    pinned: bool = False
    exempt_from_reclaim: bool = False

    client_token: Optional[str] = None

    def to_item(self, assistant_id: str) -> Dict[str, Any]:
        """Serialize for DynamoDB, omitting absent optionals.

        Optionals are omitted rather than written as ``None`` so that "has no
        opinion" stays distinguishable from "explicitly null". ``retrievalEngine``
        depends on that distinction.
        """
        item: Dict[str, Any] = {
            "PK": kb_pk(assistant_id),
            "SK": kb_sk(self.app_kb_id),
            "appKbId": self.app_kb_id,
            "ownerUserId": self.owner_user_id,
            "visibility": self.visibility,
            "provisioningState": self.provisioning_state,
            "embeddingModelId": self.embedding_model_id,
            "embeddingDimensions": Decimal(self.embedding_dimensions),
            "parserConfig": self.parser_config,
            "imageExtraction": self.image_extraction,
            "storedBytes": Decimal(self.stored_bytes),
            "reservedBytes": Decimal(self.reserved_bytes),
            "migrationGeneration": Decimal(self.migration_generation),
            "pinned": self.pinned,
            "exemptFromReclaim": self.exempt_from_reclaim,
        }

        optional = {
            "retrievalEngine": self.retrieval_engine,
            "awsKbId": self.aws_kb_id,
            "awsDataSourceId": self.aws_data_source_id,
            "lastRetrievedAt": self.last_retrieved_at,
            "migrationState": self.migration_state,
            "migrationLeaseUntil": self.migration_lease_until,
            "migrationError": self.migration_error,
            "promotedAt": self.promoted_at,
            "rolledBackAt": self.rolled_back_at,
            "retainUntil": self.retain_until,
            "clientToken": self.client_token,
        }
        item.update({k: v for k, v in optional.items() if v is not None})

        if self.migration_progress:
            item["migrationProgress"] = self.migration_progress

        return item


def resolve_engine(item: Optional[Mapping[str, Any]]) -> str:
    """Return the backend that should serve this record.

    The whole migration rests on this function's default. A record with no
    ``retrievalEngine`` attribute — which is every knowledge base that existed
    before this feature — resolves to the legacy backend. Nothing had to be
    written to make that true, and nothing has to be unwritten to roll back.

    A missing record resolves to legacy for the same reason: the absence of an
    opinion is an answer, not an error.
    """
    if not item:
        return ENGINE_LEGACY
    return ENGINE_MANAGED if item.get("retrievalEngine") == ENGINE_MANAGED else ENGINE_LEGACY


def awaiting_provisioning(item: Optional[Mapping[str, Any]]) -> bool:
    """Whether this is a managed knowledge base that is not built yet.

    A document added now must wait for the born-managed provisioning job, which
    ingests every ``provisioning`` row once the knowledge base exists. Tests the
    engine AND the absence of the AWS identifiers rather than
    ``provisioningState``, because the identifiers are what ingestion needs;
    ``records.attach_aws_ids`` sets both in one write, so they cannot disagree.

    Lives here, not beside the trigger in ``kb_upgrade``, so the crawler can ask
    it from the kb-sync image too, which carries ``kb_backend`` but not
    ``kb_upgrade``.
    """
    if resolve_engine(item) != ENGINE_MANAGED:
        return False
    item = item or {}
    return not (item.get("awsKbId") and item.get("awsDataSourceId"))


# ── Reads ────────────────────────────────────────────────────────────────────
def get_kb_record(assistant_id: str, app_kb_id: str) -> Optional[Dict[str, Any]]:
    response = _table().get_item(Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)})
    return response.get("Item")


def query_due_work(state: str, now_iso: str, limit: int = 20) -> list:
    """Records in ``state`` whose ``dueAt`` has passed, oldest first.

    Reads the sparse index, so records that have left the queue are not returned
    because they have no key — not because they were filtered out.
    """
    from boto3.dynamodb.conditions import Key

    response = _table().query(
        IndexName="KbWorkIndex",
        KeyConditionExpression=Key("GSI7_PK").eq(work_pk(state)) & Key("GSI7_SK").lte(now_iso),
        Limit=limit,
    )
    return response.get("Items", [])


# ── Transitions ──────────────────────────────────────────────────────────────
def _conditional(operation, **kwargs):
    """Run a conditional write, translating a failed guard into TransitionLost."""
    from botocore.exceptions import ClientError

    try:
        return operation(**kwargs)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise TransitionLost(
                "conditional write rejected; another writer won or the "
                "precondition no longer holds"
            ) from exc
        raise


#: The guard :func:`update_if_present` adds. Exported so a writer that already
#: carries a condition of its own (the byte cap's reservation) can AND it in.
RECORD_EXISTS = "attribute_exists(PK)"


def update_if_exists(key: Mapping[str, str], table=None, what: Optional[str] = None, **kwargs) -> bool:
    """``update_item`` on any row of this table that cannot bring the row into existence.

    The key-taking form of :func:`update_if_present`, for the rows around a
    KB_Record that are removed out from under late writers in the same way: a
    ``KBTOMB#`` tombstone cleared by a concurrent saga, a ``DOC#`` row deleted
    with its document or its agent. ``UpdateItem`` is an upsert, and even a write
    that only annotates or stamps a marker would otherwise leave a ghost item
    holding the key plus that one attribute.

    Returns ``False``, without raising, when the row is gone. ``what`` names the
    row in that log line. Callers must not pass a ``ConditionExpression``; a
    writer with a condition of its own ANDs :data:`RECORD_EXISTS` in itself.
    """
    from botocore.exceptions import ClientError

    if "ConditionExpression" in kwargs:
        raise TypeError("update_if_exists owns the ConditionExpression")
    try:
        (table if table is not None else _table()).update_item(
            Key=dict(key),
            ConditionExpression=RECORD_EXISTS,
            **kwargs,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            logger.info(
                f"{what or key.get('PK', '') + '/' + key.get('SK', '')} is gone; "
                f"skipping the write rather than recreating it"
            )
            return False
        raise
    return True


def update_if_present(assistant_id: str, app_kb_id: str, table=None, **kwargs) -> bool:
    """``update_item`` on a KB_Record that cannot bring the record into existence.

    ``UpdateItem`` is an upsert: aimed at a key that is not there, it creates an
    item holding the key plus whatever the expression sets. For a KB_Record that is
    how a teardown gets undone. The migration worker removes the record as the
    last step of deleting an agent's knowledge base, and any writer still holding
    a copy it read earlier (the reconciler's snapshot, an ingestion settling its
    bytes, a policy write finishing late) would otherwise write a ghost ``KB#``
    item carrying only its own attributes. That orphaned row is exactly what the
    teardown exists to remove.

    Returns ``False``, without raising, when the record is gone: the write had
    nothing left to describe, so dropping it is the correct outcome and not an
    error. ``table`` lets a caller pass its own module's table handle. Callers
    must not pass a ``ConditionExpression``; this function owns it.
    """
    if "ConditionExpression" in kwargs:
        raise TypeError("update_if_present owns the ConditionExpression")
    return update_if_exists(
        {"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        table=table,
        what=f"KB_Record {assistant_id}/{app_kb_id} (torn down or never created)",
        **kwargs,
    )


def create_provisioning(
    assistant_id: str,
    record: KbRecord,
) -> Dict[str, Any]:
    """Create the record, exactly once.

    ``attribute_not_exists(PK)`` makes this idempotent under concurrency: two
    callers racing to enrol the same knowledge base produce one record and one
    :class:`TransitionLost`, rather than one silently overwriting the other's
    ``clientToken`` and orphaning a half-created AWS knowledge base.
    """
    item = record.to_item(assistant_id)
    _conditional(
        _table().put_item,
        Item=item,
        ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)",
    )
    return item


def attach_knowledge_base_id(
    assistant_id: str,
    app_kb_id: str,
    aws_kb_id: str,
    now_iso: str,
) -> None:
    """Record ``awsKbId`` the moment the knowledge base exists in AWS.

    Deliberately separate from :func:`attach_aws_ids`, which needs both
    identifiers and flips the record to ``active``. This one runs *between* the
    two AWS creates, and exists because the gap between them is where a paying
    resource can be lost.

    Without it: ``CreateKnowledgeBase`` succeeds, ``CreateDataSource`` fails, and
    nothing has recorded the identifier — so the retry re-enters the create path
    and AWS refuses it, permanently, because the *name* is already taken:

        ConflictException: KnowledgeBase with name ... already exists.

    The ``clientToken`` does not save this. AWS idempotency tokens expire within
    minutes, so a retry hours or days later is a genuinely new request that
    collides on the unique name. A record stuck this way can never be retried
    successfully — which is exactly what happened to the first real migration.

    Guarded on ``attribute_not_exists(awsKbId)`` so a late-returning create from
    an abandoned attempt cannot overwrite the identifier a newer one recorded,
    and on still being ``provisioning`` so it cannot resurrect a torn-down record.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="SET awsKbId = :kb, updatedAt = :now",
        ConditionExpression=(
            "attribute_not_exists(awsKbId) AND provisioningState = :provisioning"
        ),
        ExpressionAttributeValues={
            ":kb": aws_kb_id,
            ":now": now_iso,
            ":provisioning": PROVISIONING,
        },
    )


def attach_aws_ids(
    assistant_id: str,
    app_kb_id: str,
    aws_kb_id: str,
    aws_data_source_id: str,
    now_iso: str,
) -> None:
    """Record the AWS identifiers and mark the record active.

    Guarded on still being ``provisioning`` so a late-returning create cannot
    overwrite identifiers belonging to a newer generation.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression=(
            "SET awsKbId = :kb, awsDataSourceId = :ds, "
            "provisioningState = :active, updatedAt = :now"
        ),
        ConditionExpression="provisioningState = :provisioning",
        ExpressionAttributeValues={
            ":kb": aws_kb_id,
            ":ds": aws_data_source_id,
            ":active": ACTIVE,
            ":provisioning": PROVISIONING,
            ":now": now_iso,
        },
    )


def set_resource_policy_state(
    assistant_id: str,
    app_kb_id: str,
    aws_kb_id: Optional[str],
    revision_id: Optional[str],
) -> None:
    """Record which ``awsKbId`` the resource policy is currently attached to.

    Requirement 25.7. This attribute is the whole staleness check: a policy
    attaches to an ARN, so once the record's ``awsKbId`` and this value disagree,
    the policy is on a resource nobody reads and sharing has silently stopped.
    Storing the target rather than a boolean is what turns that from an event
    somebody has to remember to fire into a comparison
    (``resource_policy.policy_is_stale``).

    Not guarded on state, deliberately. Every other writer here guards on the state
    it expects, because those transitions must not race. This one records what AWS
    has just confirmed, and a stale overwrite of the *same* fact is harmless while a
    refused write would leave the record claiming a policy target that is no longer
    true — the failure mode the attribute exists to prevent.

    Guarded only on the record existing (:func:`update_if_present`). A record that
    has been torn down claims nothing, so there is nothing for a late write to keep
    true, and an unguarded one would recreate it as a ghost.

    Passing ``None`` clears both attributes, for a knowledge base that stopped
    being shared.
    """
    if aws_kb_id is None:
        update_if_present(
            assistant_id,
            app_kb_id,
            UpdateExpression="REMOVE policyAwsKbId, policyRevisionId",
        )
        return

    values: Dict[str, Any] = {":kb": aws_kb_id}
    expression = "SET policyAwsKbId = :kb"
    if revision_id:
        expression += ", policyRevisionId = :rev"
        values[":rev"] = revision_id
    else:
        expression += " REMOVE policyRevisionId"

    update_if_present(
        assistant_id,
        app_kb_id,
        UpdateExpression=expression,
        ExpressionAttributeValues=values,
    )


def adopt_managed_engine(
    assistant_id: str,
    app_kb_id: str,
    now_iso: str,
) -> None:
    """Declare a brand-new knowledge base managed BEFORE it has been built.

    Born-managed's counterpart to :func:`promote_engine`, and deliberately not
    the same function. ``promote_engine`` is guarded on ``migrationState =
    promote`` and on the catch-up pass having converged, because it is a
    **cutover**: a corpus already exists on legacy and must be proven carried
    across before anything is switched. Here there is no corpus and nothing to
    carry — the engine is declared first precisely so the first document is
    picked up by the managed pipeline instead of the legacy one.

    That ordering is the whole point. The legacy ingestion handler skips a
    document only when its record already resolves to ``managed``
    (``handler._resolve_engine``), so a knowledge base that became managed
    *after* its first upload would have that document indexed on legacy,
    answered from legacy, and then indexed a second time on managed.

    Two guards, both necessary:

    * ``attribute_not_exists(retrievalEngine)`` — never re-declare. A record that
      is already managed (born that way, or promoted by a migration) must not have
      its ``promotedAt``/``bornManagedAt`` rewritten by a retry, and a concurrent
      second first-upload must lose rather than both "win".
    * ``provisioningState = provisioning`` — only a record that is still being
      built may be declared this way. Without it a torn-down (``deleting``) record
      could be resurrected as managed with no knowledge base behind it.

    ``upgradeNoticeDismissedAt`` is stamped here on purpose. The upgrade card
    reads a managed record as ``phase="succeeded"`` and offers the one-time "your
    knowledge base was upgraded" notice; a knowledge base that was never on legacy
    has nothing to be congratulated about, so the notice is retired before it can
    ever be shown.

    Raises :class:`TransitionLost` when either guard fails, which every caller
    treats as "somebody else got here first" rather than an error.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression=(
            "SET retrievalEngine = :managed, bornManagedAt = :now, "
            "upgradeNoticeDismissedAt = :now, updatedAt = :now"
        ),
        ConditionExpression=(
            "attribute_not_exists(retrievalEngine) "
            "AND provisioningState = :provisioning"
        ),
        ExpressionAttributeValues={
            ":managed": ENGINE_MANAGED,
            ":provisioning": PROVISIONING,
            ":now": now_iso,
        },
    )


def promote_engine(
    assistant_id: str,
    app_kb_id: str,
    generation: int,
    now_iso: str,
) -> None:
    """Flip the record to the managed backend. The single cutover write.

    Four guards, all necessary:

    * ``attribute_not_exists(retrievalEngine)`` — this knowledge base has not
      already been promoted. Without it, the other three guards all remain true
      *after* a successful promotion, so a worker that crashed between the
      promotion and the state transition promotes a second time on resume: same
      value, but a fresh ``promotedAt`` that overwrites the real cutover moment and
      a second ``KbMigrationPromoted``. Worse, two concurrent workers would both
      succeed, which is precisely what Requirement 15.10 forbids. Found by the
      convergence property test, which counted two promotions across a crash at
      the state transition. Rollback ``REMOVE``s the attribute, so this does not
      block a deliberate re-promotion.
    * ``migrationState = promote`` — only a record that reached the cutover step
      may cut over.
    * ``migrationGeneration = :gen`` — a worker whose lease expired and whose
      generation has been superseded cannot promote on stale information.
    * ``migrationProgress.migrated = migrationProgress.total`` — the catch-up
      pass has converged. Without this, promotion could strand documents written
      during migration on a backend nobody reads any more. Comparing two
      document paths keeps the check atomic with the write; passing the total in
      as a value would let it go stale between read and write.

    ``total`` is a DynamoDB reserved keyword, so the progress paths are aliased
    through ``ExpressionAttributeNames``. Without the aliases the whole condition
    is rejected as a ``ValidationException`` — loudly, which is the good case, but
    only because it never validates at all.

    Because this is one conditional write, rollback is symmetric: see
    :func:`rollback_engine`.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="SET retrievalEngine = :managed, promotedAt = :now",
        ConditionExpression=(
            "attribute_not_exists(retrievalEngine) "
            "AND migrationState = :promote "
            "AND migrationGeneration = :gen "
            "AND #progress.#migrated = #progress.#total"
        ),
        ExpressionAttributeNames={
            "#progress": "migrationProgress",
            "#migrated": "migrated",
            "#total": "total",
        },
        ExpressionAttributeValues={
            ":managed": ENGINE_MANAGED,
            ":promote": PROMOTE,
            ":gen": Decimal(generation),
            ":now": now_iso,
        },
    )


def rollback_engine(assistant_id: str, app_kb_id: str, now_iso: str) -> None:
    """Return the record to the legacy backend by REMOVING the engine attribute.

    Note the ``REMOVE``. Rollback restores the original *shape*, not a written
    legacy value, so a rolled-back record is byte-indistinguishable from one that
    never migrated. Writing ``"s3vectors"`` here would work today and quietly
    break the "absence means legacy" invariant that lets this feature ship
    without touching 1,692 existing records.

    Guarded on currently being managed so a double rollback is a no-op loss
    rather than a spurious ``rolledBackAt`` bump.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="REMOVE retrievalEngine SET rolledBackAt = :now",
        ConditionExpression="retrievalEngine = :managed",
        ExpressionAttributeValues={":managed": ENGINE_MANAGED, ":now": now_iso},
    )


def set_migration_state(
    assistant_id: str,
    app_kb_id: str,
    new_state: str,
    generation: int,
    due_at: Optional[str] = None,
    expected_states: Optional[Iterable[str]] = None,
    error: Optional[str] = None,
) -> None:
    """Move to ``new_state``, maintaining the sparse work keys.

    Entering a work-eligible state writes ``GSI7_PK``/``GSI7_SK``; entering a
    terminal state ``REMOVE``s them. The removal is the point: it is what takes
    the record out of the dispatcher's queue, and skipping it would leave a
    finished knowledge base being handed to workers forever.

    ``expected_states`` guards the transition against a concurrent writer that
    has already moved the record on. The generation is always guarded.
    """
    if new_state == RECLAIM:
        raise ReclaimNotSupported(
            "reclaim is reserved but never entered in this phase; reclaiming "
            "legacy vectors is a follow-up spec"
        )
    if new_state not in ALL_MIGRATION_STATES:
        raise ValueError(f"unknown migration state: {new_state!r}")
    if new_state in WORK_ELIGIBLE_STATES and not due_at:
        raise ValueError(f"{new_state} is work-eligible and requires due_at")

    values: Dict[str, Any] = {
        ":state": new_state,
        ":gen": Decimal(generation),
    }
    sets = ["migrationState = :state"]
    removes = []

    if new_state in TERMINAL_STATES:
        # Leaving the queue: the keys must go, not merely be ignored.
        removes.extend(["GSI7_PK", "GSI7_SK"])
    else:
        sets.extend(["GSI7_PK = :wpk", "GSI7_SK = :wsk"])
        values[":wpk"] = work_pk(new_state)
        values[":wsk"] = due_at

    if error is not None:
        sets.append("migrationError = :err")
        values[":err"] = error

    expression = f"SET {', '.join(sets)}"
    if removes:
        expression += f" REMOVE {', '.join(removes)}"

    condition = "migrationGeneration = :gen"
    if expected_states is not None:
        expected = list(expected_states)
        if not expected:
            raise ValueError("expected_states must be non-empty when provided")
        placeholders = []
        for index, state in enumerate(expected):
            placeholder = f":exp{index}"
            placeholders.append(placeholder)
            values[placeholder] = state
        condition += f" AND migrationState IN ({', '.join(placeholders)})"

    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression=expression,
        ConditionExpression=condition,
        ExpressionAttributeValues=values,
    )


def defer_verify(
    assistant_id: str,
    app_kb_id: str,
    generation: int,
    due_at: str,
) -> int:
    """Push ``verify`` out and count the attempt. Returns the new attempt count.

    "The corpus is not queryable yet" is not a verification failure — it is a
    verification that has not happened. Treating it as terminal marked a migration
    `failed` for the crime of being asked too early: the document was ingested
    correctly and became retrievable ~45 s later.

    The module docstring's "INDEXED precedes retrievable by 0.75-1.03 s" was
    measured on a warm knowledge base; a first ingest into a fresh one is far
    slower. Rather than encode either number, this defers and re-asks, bounded by
    the caller so it cannot defer forever.

    Guarded on still being ``verify`` at this generation, so a deferral cannot
    resurrect a migration that has since been promoted, failed or rolled back.
    """
    response = _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="SET GSI7_SK = :due ADD verifyAttempts :one",
        ConditionExpression=(
            "migrationGeneration = :gen AND migrationState = :verify"
        ),
        ExpressionAttributeValues={
            ":due": due_at,
            ":one": Decimal(1),
            ":gen": Decimal(generation),
            ":verify": VERIFY,
        },
        ReturnValues="UPDATED_NEW",
    )
    attempts = (response or {}).get("Attributes", {}).get("verifyAttempts")
    return int(attempts) if attempts is not None else 1


def acquire_lease(
    assistant_id: str,
    app_kb_id: str,
    lease_until: str,
    now_iso: str,
) -> None:
    """Take the worker lease, or lose the race.

    The guard admits exactly two situations: no lease has ever been taken, or the
    existing lease has expired. A live lease held by another worker rejects,
    which is what stops two workers migrating the same knowledge base and
    double-ingesting its corpus.

    ISO-8601 UTC strings compare correctly lexicographically, so the expiry test
    is a plain string comparison and stays atomic with the write.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="SET migrationLeaseUntil = :until",
        ConditionExpression=(
            "attribute_not_exists(migrationLeaseUntil) OR migrationLeaseUntil < :now"
        ),
        ExpressionAttributeValues={":until": lease_until, ":now": now_iso},
    )


def release_lease(assistant_id: str, app_kb_id: str, lease_until: str) -> None:
    """Give the worker lease back the moment a step is done with it.

    Raises :class:`TransitionLost` when there is nothing of ours to release.

    Expiry alone is not enough. The lease runs as long as the dispatcher's
    interval, and it is taken about a second after the tick that dispatched it, so
    a step that re-queues itself is still "held" when the next tick arrives. That
    worker then loses the lease to a predecessor that finished minutes earlier,
    and every re-queue costs two intervals instead of one.

    Guarded on ``migrationLeaseUntil`` still being the value this worker wrote.
    That value identifies the holder, because :func:`acquire_lease` only admits
    a write when no live lease exists, so no two live leases can share it. The
    guard means a worker that overran its lease cannot release the one its
    successor has since taken. Because it is a condition on an attribute, it also
    fails on a record a teardown has removed, and never recreates it.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="REMOVE migrationLeaseUntil",
        ConditionExpression="migrationLeaseUntil = :until",
        ExpressionAttributeValues={":until": lease_until},
    )


def retry_from_failed(
    assistant_id: str,
    app_kb_id: str,
    generation: int,
    due_at: str,
) -> None:
    """Re-enter ``shadow`` from ``failed`` on the next generation, atomically.

    One write, not two. Split into "bump the generation" then
    "set_migration_state", a crash between them leaves a record carrying a new
    generation while still ``failed`` — and with no work keys, so it is invisible
    to the dispatcher while the retry control has already reported success. The
    user would wait forever on an upgrade nothing owns.

    Guarded on **both** the old generation and still being ``failed``, so two
    concurrent retries yield one new attempt and one :class:`TransitionLost`. The
    generation bump is also what fences the abandoned attempt: every conditional
    write belonging to it is guarded on the old value, so a straggler worker
    cannot land on the new generation.

    ``migrationError`` is removed rather than left behind, so a subsequent
    failure's reason cannot be mistaken for this one's.

    ``verifyAttempts`` and ``verifyResends`` go too: they bound one attempt. Left
    behind, a migration that failed by reaching either limit failed again on the
    retry's first check, whatever had been fixed since. ``migratedDocIds`` stays,
    so a retry does not re-parse documents Bedrock already has; ``verify`` takes
    off the ones it does not.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression=(
            "SET migrationState = :shadow, migrationGeneration = :next, "
            "GSI7_PK = :wpk, GSI7_SK = :wsk "
            "REMOVE migrationError, verifyAttempts, verifyResends"
        ),
        ConditionExpression="migrationGeneration = :gen AND migrationState = :failed",
        ExpressionAttributeValues={
            ":shadow": SHADOW,
            ":failed": MIGRATION_FAILED,
            ":gen": Decimal(generation),
            ":next": Decimal(generation + 1),
            ":wpk": work_pk(SHADOW),
            ":wsk": due_at,
        },
    )


def request_teardown(
    assistant_id: str,
    app_kb_id: str,
    now_iso: str,
    *,
    attempts: int = 3,
) -> Optional[Dict[str, Any]]:
    """Queue this knowledge base for teardown because its agent is being deleted.

    Returns the record as it stood before the request, or ``None`` when there is
    no record (a legacy agent, or a retried delete that already finished). A
    record that is already queued is returned as-is, so a retried delete neither
    re-writes it nor fences the worker that may be tearing it down right now.

    **Never refuses because a worker is busy.** The generation bump is the fence:
    every write a born-managed or migration worker makes is guarded on the
    generation it read, so a worker still running against this record loses its
    next write (``TransitionLost``) instead of finishing a provisioning or a
    cutover nobody wants. The worker lease is left alone on purpose. The teardown
    step takes that same lease, so it cannot start until an in-flight step has
    let go, and a provisioning that is mid-``CreateKnowledgeBase`` still gets to
    record ``awsKbId`` (that write is guarded on ``provisioningState``, which this
    does not touch). That id is what the teardown then deletes.

    Guarded on the generation this call read, so two concurrent deletes and a
    worker's own transition cannot interleave into a lost update; a lost race
    re-reads and tries again.

    **Refuses a reserved id** (:mod:`~apis.shared.kb_backend.reserved`), returning
    ``None`` as for an absent record. The conversation-search index keeps its
    record at ``AST#conversations``, a partition with no agent in it, which is
    exactly what an orphan sweep looks for; queuing it here would delete every
    user's search index. This is the one function every agent teardown goes
    through, so the check lives here rather than at each caller.
    """
    from apis.shared.kb_backend.reserved import is_reserved_kb_id

    if is_reserved_kb_id(assistant_id) or is_reserved_kb_id(app_kb_id):
        logger.warning(f"refusing to queue reserved knowledge base {app_kb_id} for teardown")
        return None

    table = _table()
    key = {"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)}
    for _ in range(attempts):
        record = table.get_item(Key=key).get("Item")
        if not record:
            return None
        if record.get("migrationState") == TEARDOWN:
            return record
        values: Dict[str, Any] = {
            ":teardown": TEARDOWN,
            ":wpk": work_pk(TEARDOWN),
            ":due": now_iso,
            ":now": now_iso,
            ":one": Decimal(1),
        }
        if record.get("migrationGeneration") is None:
            condition = "attribute_exists(PK) AND attribute_not_exists(migrationGeneration)"
        else:
            condition = "attribute_exists(PK) AND migrationGeneration = :gen"
            values[":gen"] = record["migrationGeneration"]
        try:
            _conditional(
                table.update_item,
                Key=key,
                UpdateExpression=(
                    "SET migrationState = :teardown, GSI7_PK = :wpk, GSI7_SK = :due, "
                    "teardownRequestedAt = if_not_exists(teardownRequestedAt, :now), "
                    "updatedAt = :now ADD migrationGeneration :one"
                ),
                ConditionExpression=condition,
                ExpressionAttributeValues=values,
            )
        except TransitionLost:
            continue
        return record
    raise TransitionLost(
        f"could not queue kb {app_kb_id} for teardown: it kept changing underneath "
        f"{attempts} attempts"
    )


def defer_teardown(
    assistant_id: str,
    app_kb_id: str,
    generation: int,
    due_at: str,
    error: Optional[str] = None,
) -> None:
    """Push a teardown that did not finish back onto the queue, due at ``due_at``.

    Guarded on still being ``teardown`` at this generation, so a straggler cannot
    re-queue a record that a newer attempt already removed (the update would
    otherwise create a ghost item holding nothing but work keys).
    """
    values: Dict[str, Any] = {
        ":due": due_at,
        ":gen": Decimal(generation),
        ":teardown": TEARDOWN,
    }
    expression = "SET GSI7_SK = :due"
    if error is not None:
        expression += ", migrationError = :err"
        values[":err"] = error[:1000]
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression=expression,
        ConditionExpression="migrationGeneration = :gen AND migrationState = :teardown",
        ExpressionAttributeValues=values,
    )


def dismiss_upgrade_notice(assistant_id: str, app_kb_id: str, now_iso: str) -> None:
    """Retire the one-time post-upgrade notice.

    Unconditional on purpose: dismissing an already-dismissed notice is not a
    race worth losing, and the attribute's only reader treats any value as
    "dismissed". Guarded only on the record existing, so a dismissal for a
    knowledge base that never had a record cannot conjure one.
    """
    _conditional(
        _table().update_item,
        Key={"PK": kb_pk(assistant_id), "SK": kb_sk(app_kb_id)},
        UpdateExpression="SET upgradeNoticeDismissedAt = :now",
        ConditionExpression="attribute_exists(PK) AND attribute_exists(SK)",
        ExpressionAttributeValues={":now": now_iso},
    )
