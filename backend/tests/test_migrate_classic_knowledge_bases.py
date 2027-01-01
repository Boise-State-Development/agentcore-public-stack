"""Bulk migration of classic knowledge bases (scripts/migrate_classic_knowledge_bases.py)."""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import migrate_classic_knowledge_bases as migrate  # noqa: E402

REGION = "us-west-2"
PREFIX = "test-migrate"
TABLE = f"{PREFIX}-rag-assistants"
BUCKET = f"{PREFIX}-rag-documents"
CAP = 1000
OWNER = "user-owner-private"
APPLY = ["--apply", "--confirm-prefix", PREFIX]


@pytest.fixture()
def table(monkeypatch):
    from apis.shared import aws_clients

    # main() writes these; setting them here makes monkeypatch restore them.
    for name, value in {
        "AWS_DEFAULT_REGION": REGION,
        "AWS_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "DYNAMODB_ASSISTANTS_TABLE_NAME": TABLE,
        migrate.FLAG_MIGRATION_ENABLED: "",
        migrate.BUCKET_VARIABLE: BUCKET,
        "MANAGED_KB_PER_OWNER_DEFAULT_BYTES": str(CAP),
        "MANAGED_KB_PER_OWNER_ELEVATED_BYTES": str(CAP * 10),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLE,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        handle = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
        boto3.client("s3", region_name=REGION).create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION}
        )
        monkeypatch.setattr(aws_clients, "get_dynamodb_table", lambda *_args, **_kwargs: handle)
        yield handle


@pytest.fixture()
def deployed(monkeypatch):
    """The deployed Lambdas' settings, with migration on."""
    settings = {
        migrate.FLAG_MIGRATION_ENABLED: "true",
        migrate.BUCKET_VARIABLE: BUCKET,
        "MANAGED_KB_PER_OWNER_DEFAULT_BYTES": str(CAP),
        "MANAGED_KB_PER_OWNER_ELEVATED_BYTES": str(CAP * 10),
    }
    monkeypatch.setattr(migrate, "deployed_settings", lambda session, prefix: settings)
    return settings


def _agent(table, agent_id, sizes=(10,), status="complete", owner=OWNER, kb=None, files=True):
    if owner:
        table.put_item(Item={"PK": f"AST#{agent_id}", "SK": "METADATA", "ownerId": owner, "visibility": "SHARED"})
    for index, size in enumerate(sizes):
        table.put_item(Item={
            "PK": f"AST#{agent_id}", "SK": f"DOC#d{index}", "status": status,
            "sizeBytes": Decimal(size), "filename": "secret-name.pdf",
        })
        if files:
            boto3.client("s3", region_name=REGION).put_object(
                Bucket=BUCKET, Key=f"assistants/{agent_id}/documents/d{index}/secret-name.pdf", Body=b"x"
            )
    if kb is not None:
        table.put_item(Item={
            "PK": f"AST#{agent_id}", "SK": f"KB#{agent_id}", "migrationGeneration": Decimal(0), **kb,
        })


def _record(table, agent_id):
    return table.get_item(Key={"PK": f"AST#{agent_id}", "SK": f"KB#{agent_id}"}).get("Item")


def _run(*argv):
    return migrate.main(["--project-prefix", PREFIX, "--region", REGION, *argv])


def _outcomes(table):
    return {p.agent_id: p.outcome for p in migrate.read_fleet(table)}


def test_every_shape_gets_its_own_outcome(table):
    _agent(table, "classic")
    _agent(table, "big", sizes=(CAP, 1))
    _agent(table, "big-elevated", sizes=(CAP, 1), kb={"elevatedByteCap": True})
    _agent(table, "unprocessed", status="failed")
    _agent(table, "moving", kb={"migrationState": "verify"})
    _agent(table, "broken", kb={"migrationState": "failed", "migrationError": "DocumentsNotIndexed: secret-name.pdf"})
    _agent(table, "undone", kb={"migrationState": "retain", "rolledBackAt": "2026-10-01T00:00:00Z"})
    _agent(table, "done", kb={"retrievalEngine": "managed", "awsKbId": "k", "awsDataSourceId": "d"})
    _agent(table, "unbuilt", kb={"retrievalEngine": "managed", "migrationState": "born_managed"})
    _agent(table, "orphan", owner=None)
    _agent(table, "conversations")  # a platform-owned knowledge base
    _agent(table, "prompt-only", sizes=())

    assert _outcomes(table) == {
        "classic": migrate.READY,
        "big": migrate.OVER_CAP,
        "big-elevated": migrate.READY,
        "unprocessed": migrate.NO_READY_DOCUMENTS,
        "moving": migrate.RUNNING,
        "broken": migrate.FAILED,
        "undone": migrate.ROLLED_BACK,
        "done": migrate.MANAGED,
        "unbuilt": migrate.MANAGED_NOT_BUILT,
        "orphan": migrate.NO_AGENT,
    }


def test_the_report_writes_nothing_and_names_nobody(table, deployed, capsys, tmp_path):
    _agent(table, "classic")
    _agent(table, "broken", kb={"migrationState": "failed", "migrationError": "DocumentsNotIndexed: secret-name.pdf"})
    before = table.scan()["Items"]

    assert _run("--verbose", "--out", str(tmp_path / "r.json")) == 0

    assert table.scan()["Items"] == before
    output = capsys.readouterr().out + (tmp_path / "r.json").read_text()
    assert "REPORT ONLY" in output and "DocumentsNotIndexed" in output
    assert OWNER not in output and "secret-name" not in output


def test_apply_queues_work_the_dispatcher_can_find(table, deployed):
    _agent(table, "classic")

    assert _run(*APPLY, "--all") == 0

    record = _record(table, "classic")
    assert record["migrationState"] == "shadow"
    assert record["GSI7_PK"] == "KBWORK#shadow" and record["GSI7_SK"]
    assert (record["ownerUserId"], record["visibility"]) == (OWNER, "SHARED")
    # Promotion is the worker's, after it has checked the managed copy.
    assert "retrievalEngine" not in record


def test_apply_twice_queues_once(table, deployed, capsys):
    _agent(table, "classic")
    _run(*APPLY, "--all")
    first = _record(table, "classic")
    capsys.readouterr()

    assert _run(*APPLY, "--all") == 0

    assert _record(table, "classic") == first
    assert "queued 0 of 0" in capsys.readouterr().out


def test_limit_takes_the_smallest_first(table, deployed):
    _agent(table, "large", sizes=(500,))
    _agent(table, "small", sizes=(5,))

    _run(*APPLY, "--limit", "1")

    assert _record(table, "small") and _record(table, "large") is None


def test_agent_limits_the_run_to_that_agent(table, deployed):
    _agent(table, "one")
    _agent(table, "two")

    _run(*APPLY, "--agent", "two")

    assert _record(table, "two") and _record(table, "one") is None


def test_only_eligible_ones_are_ever_queued(table, deployed):
    _agent(table, "big", sizes=(CAP, 1))
    _agent(table, "unprocessed", status="failed")
    _agent(table, "undone", kb={"migrationState": "retain", "rolledBackAt": "2026-10-01T00:00:00Z"})
    _agent(table, "orphan", owner=None)
    before = table.scan()["Items"]

    _run(*APPLY, "--all", "--retry-failed")

    assert table.scan()["Items"] == before


def test_one_with_a_missing_file_is_reported_and_never_queued(table, deployed, capsys):
    failed = {"migrationState": "failed", "migrationError": "VerificationFailed: no record of secret-name.pdf"}
    _agent(table, "gone", sizes=(1, 2), files=False)
    _agent(table, "gone-failed", files=False, kb=failed)
    _agent(table, "fine", sizes=(50,))
    _agent(table, "done", files=False, kb={"retrievalEngine": "managed", "awsKbId": "k", "awsDataSourceId": "d"})

    assert _run(*APPLY, "--all", "--retry-failed") == 0

    assert _record(table, "fine")["migrationState"] == "shadow"
    assert _record(table, "gone") is None
    assert _record(table, "gone-failed")["migrationState"] == "failed"
    output = capsys.readouterr().out
    assert '"outcome": "missing_files"' in output and '"missingDocumentIds": ["d0", "d1"]' in output
    assert "secret-name" not in output


@pytest.mark.parametrize("bucket", ["", "not-there"])
def test_unreadable_files_refuse_apply_but_still_report(table, deployed, capsys, bucket):
    deployed[migrate.BUCKET_VARIABLE] = bucket
    _agent(table, "classic")

    assert _run() == 0
    assert "files not checked" in capsys.readouterr().err
    assert _run(*APPLY, "--all") == 1
    assert _record(table, "classic") is None


def test_a_failed_one_is_retried_only_when_asked(table, deployed):
    _agent(table, "broken", kb={"migrationState": "failed", "migrationError": "X: y"})

    _run(*APPLY, "--all")
    assert _record(table, "broken")["migrationState"] == "failed"

    _run(*APPLY, "--all", "--retry-failed")
    record = _record(table, "broken")
    assert (record["migrationState"], record["migrationGeneration"]) == ("shadow", 1)


def test_one_error_does_not_stop_the_rest(table, deployed, monkeypatch, capsys):
    from apis.app_api.kb_upgrade import service

    _agent(table, "a", sizes=(1,))
    _agent(table, "b", sizes=(2,))
    real = service.enroll

    async def flaky(agent_id, **kwargs):
        if agent_id == "a":
            raise RuntimeError("throttled")
        return await real(agent_id, **kwargs)

    monkeypatch.setattr(service, "enroll", flaky)

    assert _run(*APPLY, "--all") == 1
    assert _record(table, "b")["migrationState"] == "shadow"
    assert "throttled" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["", "false"])
def test_apply_refuses_while_the_deployment_has_migration_off(table, deployed, capsys, flag):
    deployed[migrate.FLAG_MIGRATION_ENABLED] = flag
    _agent(table, "classic")

    assert _run(*APPLY, "--all") == 1

    assert _record(table, "classic") is None
    assert "CDK_MANAGED_KB_MIGRATION_ENABLED=true" in capsys.readouterr().err


def test_an_unreadable_deployment_refuses_apply_but_still_reports(table, monkeypatch):
    def unreadable(session, prefix):
        raise migrate.PreflightError("no such parameter")

    monkeypatch.setattr(migrate, "deployed_settings", unreadable)
    _agent(table, "classic")

    assert _run() == 0
    assert _run(*APPLY, "--all") == 1
    assert _record(table, "classic") is None


@pytest.mark.parametrize("argv", [
    ["--apply", "--all"],
    ["--apply", "--confirm-prefix", "other", "--all"],
    APPLY,
    [*APPLY, "--all", "--limit", "1"],
])
def test_apply_needs_the_right_prefix_and_an_explicit_size(argv):
    assert _run(*argv) == 2


class _Session:
    """Just the two clients ``deployed_settings`` reads."""

    def __init__(self, environments):
        self.environments = environments

    def client(self, name):
        if name == "ssm":
            return SimpleNamespace(get_parameter=self._parameter)
        return SimpleNamespace(get_function_configuration=lambda FunctionName: {
            "Environment": {"Variables": self.environments[FunctionName]}
        })

    def _parameter(self, Name):
        slug = Name.removeprefix(f"/{PREFIX}/kb-migration/").removesuffix("-function-name")
        if slug not in self.environments:
            raise ClientError({"Error": {"Code": "ParameterNotFound", "Message": Name}}, "GetParameter")
        return {"Parameter": {"Value": slug}}


def test_settings_come_from_the_lambdas_that_act_on_them():
    session = _Session({
        "dispatcher": {migrate.FLAG_MIGRATION_ENABLED: "true"},
        "worker": {migrate.FLAG_MIGRATION_ENABLED: "false", "MANAGED_KB_PER_OWNER_DEFAULT_BYTES": "7",
                   migrate.BUCKET_VARIABLE: "docs", "OTHER": "x"},
    })
    assert migrate.deployed_settings(session, PREFIX) == {
        migrate.FLAG_MIGRATION_ENABLED: "true", "MANAGED_KB_PER_OWNER_DEFAULT_BYTES": "7",
        migrate.BUCKET_VARIABLE: "docs",
    }
    with pytest.raises(migrate.PreflightError):
        migrate.deployed_settings(_Session({"worker": {}}), PREFIX)


def test_the_parameter_names_match_the_ones_cdk_publishes():
    construct = os.path.join(
        os.path.dirname(__file__), "..", "..", "infrastructure", "lib", "constructs", "managed-kb",
        "kb-migration-construct.ts",
    )
    with open(construct) as fh:
        source = fh.read()
    assert "`kb-migration/${slug}-function-name`" in source
    assert "'dispatcher', this.dispatcherLambda" in source and "'worker', this.workerLambda" in source
