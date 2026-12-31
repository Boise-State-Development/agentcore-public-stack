"""Finish deleting documents that a late status write brought back.

An owner who deleted a document while the classic pipeline was still processing it
got it back, in part: the pipeline's last status write recreated the ``DOC#`` row with
only a status on it. The app hides such a row, so the owner cannot remove it, but the
text is still in the vector index and the row says ``complete``, so an agent on the
classic engine still answers from it. It also blocks the agent's knowledge base
upgrade, because its original file is gone. The writes are fixed; this script clears
what they left before the fix.

``cleanup_stray_doc_rows.py`` covers rows whose id was never a document id, and
``cleanup_orphaned_agent_rows.py`` covers agents that no longer exist.

WHAT IT DOES
------------
1. Scans the table for live agents (a ``METADATA`` row).
2. A **leftover** is a ``DOC#DOC-…`` row with none of ``createdAt``, ``documentId``,
   ``filename`` and ``s3Key``. ``create_document`` writes all four, and nothing removes
   them, so a row without any was made by a status write on a deleted document.
3. Reports each one, with how many pieces of its text are still in the vector index.
4. With ``--apply``, removes the text from the vector index, checks that it is gone,
   removes the document from the managed knowledge base when the agent uses one, and
   only then deletes the row. If a step fails, the row stays and the next run retries.

Left alone, and reported with the reason:

* a row younger than ``--min-age-hours`` (default 24);
* a row with a file still under ``assistants/{agentId}/documents/{documentId}/``, which
  a person should look at;
* an agent whose knowledge base upgrade is running now. Run it again afterwards.

SAFETY
------
* **Read-only by default.** Nothing is written without ``--apply``, and ``--apply``
  requires ``--confirm-prefix`` equal to ``--project-prefix``.
* The row delete is conditional on the row still having no ``createdAt`` or ``s3Key``.
* ``--agent`` limits a run to named agent ids.
* **Deploy the fix first.** Until then a new leftover can appear at any time.

Run (a human, not CI; production is read-only from agents)::

    AWS_PROFILE=dev-ai backend/.venv/bin/python backend/scripts/cleanup_resurrected_doc_rows.py \\
        --project-prefix dev-boisestateai-v2 --region us-west-2                   # report only
    ... --apply --confirm-prefix dev-boisestateai-v2                                # clean up

The report names agent and document ids only.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from cleanup_orphaned_agent_rows import configure  # noqa: E402

#: Written by ``document_service.create_document`` on every real document.
REAL_DOCUMENT_FIELDS = ("createdAt", "documentId", "filename", "s3Key")
#: ``KB#`` states in which the upgrade worker is reading the agent's documents.
UPGRADE_RUNNING = ("shadow", "verify", "promote")


@dataclass
class Leftover:
    agent_id: str
    document_id: str
    status: str
    updated_at: str
    engine: str
    upgrade_state: str
    vectors: int = 0
    skip: str = ""
    result: str = ""

    def summary(self) -> Dict[str, Any]:
        return {
            "agentId": self.agent_id,
            "documentId": self.document_id,
            "status": self.status,
            "updatedAt": self.updated_at,
            "engine": self.engine,
            "searchablePieces": self.vectors,
            "action": f"leave ({self.skip})" if self.skip else "remove",
            **({"result": self.result} if self.result else {}),
        }


def find_leftovers(
    items: Sequence[Dict[str, Any]], now: datetime, min_age_hours: float
) -> List[Leftover]:
    """Rows brought back by a late write, on live agents, from a table scan."""
    partitions: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for item in items:
        if str(item.get("PK", "")).startswith("AST#"):
            partitions[item["PK"]].append(item)

    cutoff = (now - timedelta(hours=min_age_hours)).strftime("%Y-%m-%dT%H:%M:%S")
    leftovers: List[Leftover] = []
    for pk, rows in sorted(partitions.items()):
        agent_id = pk.split("#", 1)[1]
        if not any(row["SK"] == "METADATA" for row in rows):
            continue
        kb = next((row for row in rows if row["SK"] == f"KB#{agent_id}"), {})
        for row in sorted(rows, key=lambda r: r["SK"]):
            if not row["SK"].startswith("DOC#DOC-") or any(row.get(f) for f in REAL_DOCUMENT_FIELDS):
                continue
            leftover = Leftover(
                agent_id=agent_id,
                document_id=row["SK"].split("#", 1)[1],
                status=str(row.get("status")),
                updated_at=str(row.get("updatedAt") or ""),
                engine="managed" if kb.get("retrievalEngine") == "managed" else "classic",
                upgrade_state=str(kb.get("migrationState") or ""),
            )
            if leftover.updated_at[:19] > cutoff:
                leftover.skip = "too recent"
            elif leftover.upgrade_state in UPGRADE_RUNNING:
                leftover.skip = "upgrade running"
            leftovers.append(leftover)
    return leftovers


# ── AWS ──────────────────────────────────────────────────────────────────────
def scan_table(table) -> List[Dict[str, Any]]:
    kwargs: Dict[str, Any] = {
        "ProjectionExpression": (
            "PK, SK, #s, updatedAt, createdAt, documentId, filename, s3Key, retrievalEngine, migrationState"
        ),
        "FilterExpression": "SK = :meta OR begins_with(SK, :doc) OR begins_with(SK, :kb)",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": {":meta": "METADATA", ":doc": "DOC#", ":kb": "KB#"},
    }
    items: List[Dict[str, Any]] = []
    while True:
        page = table.scan(**kwargs)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def vector_keys(client, bucket: str, index: str, document_id: str) -> List[str]:
    """The document's keys in the index. Raises rather than under-reporting."""
    from apis.shared.embeddings.bedrock_embeddings import GET_VECTORS_MAX_KEYS

    keys: List[str] = []
    start = 0
    while True:
        response = client.get_vectors(
            vectorBucketName=bucket,
            indexName=index,
            keys=[f"{document_id}#{i}" for i in range(start, start + GET_VECTORS_MAX_KEYS)],
        )
        found = [v["key"] for v in response.get("vectors", [])]
        if not found:
            return keys
        keys.extend(found)
        start += GET_VECTORS_MAX_KEYS


def has_source_file(s3, bucket: str, leftover: Leftover) -> bool:
    prefix = f"assistants/{leftover.agent_id}/documents/{leftover.document_id}/"
    return bool(s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1).get("Contents"))


def delete_row(table, leftover: Leftover) -> bool:
    from botocore.exceptions import ClientError

    try:
        table.delete_item(
            Key={"PK": f"AST#{leftover.agent_id}", "SK": f"DOC#{leftover.document_id}"},
            ConditionExpression=(
                "attribute_exists(PK) AND attribute_not_exists(createdAt) AND attribute_not_exists(s3Key)"
            ),
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    return True


def remove_from_managed(leftover: Leftover) -> bool:
    """Remove the document from the agent's managed knowledge base, if it has one."""
    from apis.app_api.documents.services.cleanup_service import _delete_managed_documents_with_retries

    return asyncio.run(
        _delete_managed_documents_with_retries(leftover.agent_id, leftover.document_id, 3, 0.5)
    )


def clean(leftover: Leftover, table, vectors, names: Dict[str, str]) -> str:
    """Text first, row last: the row is what a retry finds."""
    bucket = names["S3_ASSISTANTS_VECTOR_STORE_BUCKET_NAME"]
    index = names["S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME"]
    keys = vector_keys(vectors, bucket, index, leftover.document_id)
    for start in range(0, len(keys), 100):
        vectors.delete_vectors(vectorBucketName=bucket, indexName=index, keys=keys[start:start + 100])
    if keys and vector_keys(vectors, bucket, index, leftover.document_id):
        return "kept (text still in the index)"
    if not remove_from_managed(leftover):
        return "kept (managed delete failed)"
    return "removed" if delete_row(table, leftover) else "kept (changed since scan)"


# ── CLI ──────────────────────────────────────────────────────────────────────
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project-prefix", required=True, help="e.g. dev-boisestateai-v2")
    p.add_argument("--region", default="us-west-2")
    p.add_argument("--profile", default=None, help="AWS profile name (or set AWS_PROFILE)")
    p.add_argument("--agent", action="append", default=[], help="Only these agent ids (repeatable)")
    p.add_argument("--min-age-hours", type=float, default=24.0, help="Skip rows younger than this")
    p.add_argument("--apply", action="store_true", help="Clean up; without it the run only reports")
    p.add_argument("--confirm-prefix", default=None, help="Required with --apply; must equal --project-prefix")
    p.add_argument("--table", default=None, help="Override {prefix}-rag-assistants")
    p.add_argument("--documents-bucket", default=None, help="Override {prefix}-rag-documents-{account}")
    p.add_argument("--vector-bucket", default=None, help="Override {prefix}-rag-vector-store-v1-{account}")
    p.add_argument("--vector-index", default=None, help="Override {prefix}-rag-vector-index-v1")
    p.add_argument("--out", default=None, help="Write the JSON report here")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.apply and args.confirm_prefix != args.project_prefix:
        print("--apply requires --confirm-prefix equal to --project-prefix", file=sys.stderr)
        return 2
    if args.profile:
        os.environ["AWS_PROFILE"] = args.profile

    import boto3

    account = boto3.client("sts", region_name=args.region).get_caller_identity()["Account"]
    names = configure(args, account)
    table = boto3.resource("dynamodb", region_name=args.region).Table(names["DYNAMODB_ASSISTANTS_TABLE_NAME"])
    s3 = boto3.client("s3", region_name=args.region)
    vectors = boto3.client("s3vectors", region_name=args.region)

    leftovers = find_leftovers(scan_table(table), datetime.now(timezone.utc), args.min_age_hours)
    if args.agent:
        leftovers = [item for item in leftovers if item.agent_id in set(args.agent)]

    print(f"{'APPLY' if args.apply else 'REPORT ONLY'}: {table.name}, {len(leftovers)} deleted documents came back")
    failed = False
    for leftover in leftovers:
        try:
            leftover.vectors = len(
                vector_keys(
                    vectors,
                    names["S3_ASSISTANTS_VECTOR_STORE_BUCKET_NAME"],
                    names["S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME"],
                    leftover.document_id,
                )
            )
            if not leftover.skip and has_source_file(s3, names["S3_ASSISTANTS_DOCUMENTS_BUCKET_NAME"], leftover):
                leftover.skip = "a file is still stored"
            if args.apply and not leftover.skip:
                leftover.result = clean(leftover, table, vectors, names)
        except Exception as exc:  # noqa: BLE001 - one document must not stop the rest
            leftover.result = f"kept (error: {type(exc).__name__}: {exc})"
        failed = failed or leftover.result.startswith("kept")
        print(json.dumps(leftover.summary()), flush=True)

    if args.apply:
        outcome = collections.Counter((item.result or "left").split(" ", 1)[0] for item in leftovers)
        print(json.dumps({"outcome": dict(outcome)}))
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(
                {
                    "table": table.name,
                    "applied": args.apply,
                    "generatedAt": datetime.now(timezone.utc).isoformat(),
                    "leftovers": [item.summary() for item in leftovers],
                },
                fh,
                indent=2,
            )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
