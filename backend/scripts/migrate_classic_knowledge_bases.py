"""Move a deployment's classic (S3 Vectors) knowledge bases to Bedrock Managed KB, in bulk.

An owner can move one knowledge base with the Upgrade button. This does the same for a
whole deployment, which is what retiring the classic pipeline needs: owners who never
open their agent never click Upgrade.

It adds no migration path of its own. ``--apply`` calls the function behind the button
(``kb_upgrade.service.enroll``), which queues the knowledge base for the background
worker's ``shadow -> verify -> promote -> retain`` steps. The worker re-reads each
original file from S3, and the knowledge base keeps answering from the classic index
until the managed copy has been checked. One that fails stays classic and keeps working.

WHAT THE REPORT SAYS, per agent that has documents
--------------------------------------------------
* ``ready``             classic, with documents to carry across. ``--apply`` queues these.
* ``over_cap``          classic, but larger than the owner's byte cap, so the worker would
                        refuse it. Raise ``CDK_MANAGED_KB_PER_OWNER_BYTES`` first.
* ``missing_files``     classic, but the original file of at least one processed document
                        is not in S3, so the worker would refuse it. The report lists the
                        document ids. Remove those documents, then upload them again if
                        possible; a new upload alone leaves the old one. Never queued.
* ``no_ready_documents`` classic, and no document ever finished processing. Nothing to
                        carry across.
* ``running``           queued, or part-way through.
* ``failed``            an earlier attempt failed. Queued again only with
                        ``--retry-failed``; the report names the kind of failure.
* ``rolled_back``       somebody moved it back to classic on purpose. Never queued.
* ``managed``           done.
* ``managed_not_built`` declared managed, but AWS never built it, so its documents can't be
                        searched. This script can't fix it; see the worker's logs.
* ``no_agent``          documents whose agent row is gone. Never queued
                        (``cleanup_orphaned_agent_rows.py``).

SAFETY
------
* **Report only by default.** ``--apply`` needs ``--confirm-prefix`` equal to
  ``--project-prefix``, and a size: ``--limit N``, ``--agent ID`` or ``--all``.
* ``--apply`` first reads the deployed migration Lambdas and refuses if
  ``CDK_MANAGED_KB_MIGRATION_ENABLED`` isn't on there, because nothing would ever pick up
  the queued work. The byte caps and the documents bucket come from the same place, so
  they are the real ones.
* ``--apply`` also refuses if it can't read that bucket, because it could not tell which
  knowledge bases have files missing. Your credentials need to list it.
* Smallest knowledge bases go first, so a small ``--limit`` is a cheap trial.
* Safe to re-run: a knowledge base that is running or done is not queued twice.
* Managed storage bills about $5.00/GB-month; the report prints the estimate.
* The output holds agent and document ids, counts and byte totals. No names, file names or user ids.

Run it (a person, not CI), then run the report again to follow progress. The worker's
schedule takes up to 20 knowledge bases every 15 minutes::

    cd backend
    uv run python scripts/migrate_classic_knowledge_bases.py --project-prefix my-prefix --region us-west-2
    ... --apply --confirm-prefix my-prefix --limit 5
    ... --apply --confirm-prefix my-prefix --all
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "common"))

from platform_resources import read_resource_name  # noqa: E402

READY = "ready"
OVER_CAP = "over_cap"
MISSING_FILES = "missing_files"
NO_READY_DOCUMENTS = "no_ready_documents"
RUNNING = "running"
FAILED = "failed"
ROLLED_BACK = "rolled_back"
MANAGED = "managed"
MANAGED_NOT_BUILT = "managed_not_built"
NO_AGENT = "no_agent"

#: Outcomes that still depend on the classic pipeline, in report order.
CLASSIC_OUTCOMES = (
    READY, OVER_CAP, MISSING_FILES, NO_READY_DOCUMENTS, RUNNING, FAILED, ROLLED_BACK, NO_AGENT,
)
ALL_OUTCOMES = CLASSIC_OUTCOMES + (MANAGED, MANAGED_NOT_BUILT)

MANAGED_USD_PER_GB_MONTH = 5.00

FLAG_MIGRATION_ENABLED = "MANAGED_KB_MIGRATION_ENABLED"
CAP_VARIABLES = ("MANAGED_KB_PER_OWNER_DEFAULT_BYTES", "MANAGED_KB_PER_OWNER_ELEVATED_BYTES")
BUCKET_VARIABLE = "S3_ASSISTANTS_DOCUMENTS_BUCKET_NAME"


class PreflightError(Exception):
    """The deployment can't run these migrations, or can't be read to find out."""


@dataclass
class KbPlan:
    agent_id: str
    outcome: str
    documents: int = 0
    not_carried: int = 0
    bytes: int = 0
    owner_id: str = ""
    visibility: str = "PRIVATE"
    detail: str = ""
    missing_document_ids: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        """What is printed. Never the owner id."""
        out: Dict[str, Any] = {
            "agentId": self.agent_id,
            "outcome": self.outcome,
            "documents": self.documents,
            "notCarried": self.not_carried,
            "bytes": self.bytes,
        }
        if self.detail:
            out["detail"] = self.detail
        if self.missing_document_ids:
            out["missingDocumentIds"] = self.missing_document_ids
        return out


def plan_kb(
    agent_id: str,
    metadata: Optional[Dict[str, Any]],
    record: Optional[Dict[str, Any]],
    documents: Sequence[Dict[str, Any]],
) -> KbPlan:
    """Where one knowledge base stands, from its rows alone."""
    from apis.app_api.kb_migration.worker import document_bytes, is_complete
    from apis.shared.kb_backend import byte_cap
    from apis.shared.kb_backend import records as r

    record = record or {}
    complete = [item for item in documents if is_complete(item)]
    plan = KbPlan(
        agent_id=agent_id,
        outcome=READY,
        documents=len(complete),
        not_carried=len(documents) - len(complete),
        bytes=sum(document_bytes(item) for item in complete),
        owner_id=str((metadata or {}).get("ownerId") or ""),
        visibility=str((metadata or {}).get("visibility") or "PRIVATE"),
    )
    state = str(record.get("migrationState") or "")
    cap = byte_cap.per_owner_cap(bool(record.get("elevatedByteCap")))

    if r.resolve_engine(record) == r.ENGINE_MANAGED:
        plan.outcome = MANAGED_NOT_BUILT if r.awaiting_provisioning(record) else MANAGED
    elif not plan.owner_id:
        plan.outcome = NO_AGENT
    elif state in r.WORK_ELIGIBLE_STATES:
        plan.outcome = RUNNING
        plan.detail = state
    elif record.get("rolledBackAt"):
        plan.outcome = ROLLED_BACK
    elif not complete:
        plan.outcome = NO_READY_DOCUMENTS
    elif plan.bytes > cap:
        plan.outcome = OVER_CAP
        plan.detail = f"cap is {cap} bytes"
    elif state == r.MIGRATION_FAILED:
        plan.outcome = FAILED
        # Stored as "ExceptionName: message". The message can quote a file name.
        plan.detail = str(record.get("migrationError") or "").split(":", 1)[0]
    return plan


# ── AWS ──────────────────────────────────────────────────────────────────────
def _pages(table, **kwargs: Any) -> Iterator[Dict[str, Any]]:
    while True:
        page = table.scan(**kwargs)
        yield from page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def read_fleet(table, s3=None, bucket: str = "") -> List[KbPlan]:
    """A plan for every agent that has documents, smallest knowledge base first.

    With ``bucket``, the ones ``--apply`` could queue are also checked for original
    files that are gone, which the rows alone can't show.
    """
    from apis.shared.kb_backend.reserved import is_reserved_kb_id

    metadata: Dict[str, Dict[str, Any]] = {}
    records: Dict[str, Dict[str, Any]] = {}
    documents: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    rows = _pages(
        table,
        FilterExpression="begins_with(SK, :kb) OR begins_with(SK, :doc) OR SK = :meta",
        ExpressionAttributeValues={":kb": "KB#", ":doc": "DOC#", ":meta": "METADATA"},
    )
    for row in rows:
        pk, sk = str(row["PK"]), str(row["SK"])
        if not pk.startswith("AST#"):
            continue
        agent_id = pk.split("#", 1)[1]
        if is_reserved_kb_id(agent_id):
            continue
        if sk == "METADATA":
            metadata[agent_id] = row
        elif sk == f"KB#{agent_id}":
            records[agent_id] = row
        elif sk.startswith("DOC#"):
            documents[agent_id].append(row)

    plans = [
        plan_kb(agent_id, metadata.get(agent_id), records.get(agent_id), items)
        for agent_id, items in documents.items()
    ]
    if bucket:
        for plan in plans:
            if plan.outcome in (READY, FAILED):
                check_files(plan, documents[plan.agent_id], s3, bucket)
    return sorted(plans, key=lambda p: (p.bytes, p.documents, p.agent_id))


def check_files(plan: KbPlan, documents: Sequence[Dict[str, Any]], s3, bucket: str) -> None:
    """Mark ``plan`` ``missing_files`` if the worker would refuse it for that."""
    from botocore.exceptions import BotoCoreError, ClientError

    from apis.app_api.kb_migration import worker

    complete = [item for item in documents if worker.is_complete(item)]
    try:
        missing = worker.missing_source_files(plan.agent_id, complete, bucket, s3)
    except (BotoCoreError, ClientError) as exc:
        raise PreflightError(f"could not check the original files in {bucket}: {exc}") from exc
    if missing:
        plan.outcome = MISSING_FILES
        plan.missing_document_ids = sorted(worker.document_id_of(item) for item in missing)


def deployed_settings(session, project_prefix: str) -> Dict[str, str]:
    """The migration Lambdas' own environment: the flag, the byte caps and the bucket."""
    from botocore.exceptions import BotoCoreError, ClientError

    ssm, lambda_client = session.client("ssm"), session.client("lambda")

    def environment(slug: str) -> Dict[str, str]:
        parameter = f"/{project_prefix}/kb-migration/{slug}-function-name"
        try:
            name = read_resource_name(ssm, parameter)
            config = lambda_client.get_function_configuration(FunctionName=name)
        except (BotoCoreError, ClientError) as exc:
            raise PreflightError(f"could not read the kb-migration {slug} Lambda via {parameter}: {exc}") from exc
        return config.get("Environment", {}).get("Variables", {})

    # The dispatcher decides whether queued work is picked up; the worker enforces the caps.
    worker = environment("worker")
    settings = {FLAG_MIGRATION_ENABLED: environment("dispatcher").get(FLAG_MIGRATION_ENABLED, "")}
    settings.update({name: worker[name] for name in (*CAP_VARIABLES, BUCKET_VARIABLE) if worker.get(name)})
    return settings


# ── Queueing ─────────────────────────────────────────────────────────────────
def select(plans: Sequence[KbPlan], args: argparse.Namespace) -> List[KbPlan]:
    """The knowledge bases ``--apply`` would queue, in order."""
    wanted = {READY, FAILED} if args.retry_failed else {READY}
    chosen = [p for p in plans if p.outcome in wanted]
    return chosen if args.limit is None else chosen[: args.limit]


async def queue(plan: KbPlan) -> Dict[str, Any]:
    from apis.app_api.kb_upgrade import service

    if plan.outcome == FAILED:
        response = await service.retry(plan.agent_id, owner_user_id=plan.owner_id)
    else:
        response = await service.enroll(
            plan.agent_id, owner_user_id=plan.owner_id, visibility=plan.visibility
        )
    return {"agentId": plan.agent_id, "queued": response.started, "phase": response.phase}


def queue_all(plans: Sequence[KbPlan]) -> List[Dict[str, Any]]:
    """Queue one at a time. One refusal is reported and does not stop the rest."""
    results = []
    for plan in plans:
        try:
            result = asyncio.run(queue(plan))
        except Exception as exc:  # noqa: BLE001 — reported per knowledge base
            result = {"agentId": plan.agent_id, "queued": False, "error": f"{type(exc).__name__}: {exc}"}
        results.append(result)
        print(json.dumps(result), flush=True)
    return results


# ── Output ───────────────────────────────────────────────────────────────────
def totals(plans: Sequence[KbPlan]) -> Dict[str, Dict[str, int]]:
    out = {name: {"knowledgeBases": 0, "documents": 0, "bytes": 0} for name in ALL_OUTCOMES}
    for plan in plans:
        row = out[plan.outcome]
        row["knowledgeBases"] += 1
        row["documents"] += plan.documents
        row["bytes"] += plan.bytes
    return out


def print_report(plans: Sequence[KbPlan], verbose: bool) -> None:
    by_outcome = totals(plans)
    print(f"{'outcome':<20}{'KBs':>6}{'documents':>11}{'MB':>10}")
    for name, row in by_outcome.items():
        print(f"{name:<20}{row['knowledgeBases']:>6}{row['documents']:>11}{row['bytes'] / 1e6:>10.1f}")
    left = sum(by_outcome[name]["knowledgeBases"] for name in CLASSIC_OUTCOMES)
    cost = by_outcome[READY]["bytes"] / 1e9 * MANAGED_USD_PER_GB_MONTH
    print(f"\nstill on classic: {left}")
    print(f"managed storage for the ready ones: about ${cost:.2f}/month")
    for plan in plans:
        # The ones a person has to look at are always listed.
        if verbose or plan.outcome in (OVER_CAP, MISSING_FILES, FAILED, ROLLED_BACK, MANAGED_NOT_BUILT, NO_AGENT):
            print(json.dumps(plan.summary()))


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project-prefix", required=True, help="The deployment's CDK_PROJECT_PREFIX")
    p.add_argument("--region", default=None, help="Defaults to the profile's region")
    p.add_argument("--profile", default=None, help="AWS profile name (or set AWS_PROFILE)")
    p.add_argument("--table", default=None, help="Override {prefix}-rag-assistants")
    p.add_argument("--apply", action="store_true", help="Queue migrations; without it the run only reports")
    p.add_argument("--confirm-prefix", default=None, help="Required with --apply; must equal --project-prefix")
    p.add_argument("--limit", type=positive_int, default=None, help="Queue at most this many, smallest first")
    p.add_argument("--all", action="store_true", help="Queue every eligible knowledge base")
    p.add_argument("--agent", action="append", default=[], help="Only these agent ids (repeatable)")
    p.add_argument("--retry-failed", action="store_true", help="Also queue ones whose last attempt failed")
    p.add_argument("--verbose", action="store_true", help="List every knowledge base, not only the odd ones")
    p.add_argument("--out", default=None, help="Write the JSON report here")
    return p.parse_args(argv)


def usage_error(args: argparse.Namespace) -> Optional[str]:
    if args.all and args.limit is not None:
        return "--all and --limit contradict each other"
    if args.apply and args.confirm_prefix != args.project_prefix:
        return "--apply requires --confirm-prefix equal to --project-prefix"
    if args.apply and not (args.all or args.agent or args.limit is not None):
        return "--apply requires --limit N, --agent ID or --all"
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    problem = usage_error(args)
    if problem:
        print(problem, file=sys.stderr)
        return 2

    import boto3

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    if not session.region_name:
        print("no AWS region: pass --region", file=sys.stderr)
        return 2
    table_name = args.table or f"{args.project_prefix}-rag-assistants"
    # The shared record code finds its table, region and credentials here.
    if args.profile:
        os.environ["AWS_PROFILE"] = args.profile
    os.environ["AWS_REGION"] = os.environ["AWS_DEFAULT_REGION"] = session.region_name
    os.environ["DYNAMODB_ASSISTANTS_TABLE_NAME"] = table_name

    try:
        settings = deployed_settings(session, args.project_prefix)
    except PreflightError as exc:
        if args.apply:
            print(f"refusing to queue anything: {exc}", file=sys.stderr)
            return 1
        print(f"warning: {exc}\nwarning: using the default byte caps", file=sys.stderr)
        settings = {FLAG_MIGRATION_ENABLED: ""}
    os.environ.update(settings)

    from apis.app_api.kb_upgrade.service import migration_enabled

    enabled = migration_enabled()
    if args.apply and not enabled:
        print(
            "refusing to queue anything: migration is off in this deployment, so nothing would pick it up. "
            "Set CDK_MANAGED_KB_MIGRATION_ENABLED=true and deploy platform.yml first.",
            file=sys.stderr,
        )
        return 1

    table = session.resource("dynamodb").Table(table_name)
    try:
        bucket = settings.get(BUCKET_VARIABLE, "")
        if not bucket:
            raise PreflightError("the documents bucket is unknown, so missing files can't be checked for")
        plans = read_fleet(table, session.client("s3"), bucket)
    except PreflightError as exc:
        if args.apply:
            print(f"refusing to queue anything: {exc}", file=sys.stderr)
            return 1
        print(f"warning: {exc}\nwarning: files not checked; some 'ready' ones may fail", file=sys.stderr)
        plans = read_fleet(table)
    if args.agent:
        found = {p.agent_id for p in plans}
        for agent_id in sorted(set(args.agent) - found):
            print(f"warning: {agent_id} has no documents or does not exist", file=sys.stderr)
        plans = [p for p in plans if p.agent_id in set(args.agent)]

    print(f"{'APPLY' if args.apply else 'REPORT ONLY'}: {table_name}")
    print(f"migration in this deployment: {'on' if enabled else 'off or unknown'}\n")
    print_report(plans, args.verbose)

    chosen = select(plans, args)
    results: List[Dict[str, Any]] = []
    if args.apply:
        print(f"\nqueueing {len(chosen)}:")
        results = queue_all(chosen)
        print(f"queued {sum(r['queued'] for r in results)} of {len(chosen)}; run the report again to follow progress")
    else:
        print(f"\n--apply with these options would queue {len(chosen)}")

    if args.out:
        report = {
            "table": table_name,
            "applied": args.apply,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "totals": totals(plans),
            "knowledgeBases": [p.summary() for p in plans],
            "queued": results,
        }
        with open(args.out, "w") as fh:
            json.dump(report, fh, indent=2)
    return 1 if any("error" in r for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
