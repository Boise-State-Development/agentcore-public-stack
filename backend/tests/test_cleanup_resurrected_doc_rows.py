"""The one-off cleanup of deleted documents a late write brought back
(scripts/cleanup_resurrected_doc_rows.py)."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import cleanup_resurrected_doc_rows as cleanup  # noqa: E402

REGION = "us-east-1"
TABLE = "test-rag-assistants"
BUCKET = "test-rag-documents"
LIVE = "ast-live00000001"
BUSY = "ast-busy00000001"
GONE = "ast-gone00000001"
REAL = "DOC-000000000001"
BACK = "DOC-000000000002"
OLD = "2026-01-01T00:00:00.000000Z"


def _row(agent, sk, **fields):
    return {"PK": f"AST#{agent}", "SK": sk, **fields}


def _back(agent, document_id=BACK, updated=OLD):
    return _row(agent, f"DOC#{document_id}", status="complete", chunkCount=2, updatedAt=updated)


class FakeVectors:
    """GetVectors/DeleteVectors over a set of keys."""

    def __init__(self, keys):
        self.keys = set(keys)
        self.delete_works = True

    def get_vectors(self, *, keys, **_):
        assert len(keys) <= 100
        return {"vectors": [{"key": k} for k in keys if k in self.keys]}

    def delete_vectors(self, *, keys, **_):
        if self.delete_works:
            self.keys -= set(keys)


@pytest.fixture()
def env(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    # configure() exports resource names; register them so they are restored.
    for name in (
        "DYNAMODB_ASSISTANTS_TABLE_NAME",
        "S3_ASSISTANTS_DOCUMENTS_BUCKET_NAME",
        "S3_ASSISTANTS_VECTOR_STORE_BUCKET_NAME",
        "S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
    ):
        monkeypatch.setenv(name, REGION if "REGION" in name else "unset")
    managed = []
    monkeypatch.setattr(cleanup, "remove_from_managed", lambda item: managed.append(item.document_id) or True)
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET)
        table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)
        for item in (
            _row(LIVE, "METADATA"),
            _row(LIVE, f"DOC#{REAL}", status="complete", createdAt=OLD, documentId=REAL, filename="a.pdf", s3Key="k"),
            _back(LIVE),
        ):
            table.put_item(Item=item)
        # 150 pieces: more than one GetVectors page, and more than the row's chunkCount.
        vectors = FakeVectors([f"{BACK}#{i}" for i in range(150)] + [f"{REAL}#0"])
        real_client = boto3.client
        monkeypatch.setattr(
            boto3, "client", lambda name, *a, **k: vectors if name == "s3vectors" else real_client(name, *a, **k)
        )
        yield type("Env", (), {"table": table, "vectors": vectors, "s3": s3, "managed": managed})


def _run(*extra):
    return cleanup.main(
        ["--project-prefix", "p", "--region", REGION, "--table", TABLE, "--documents-bucket", BUCKET, *extra]
    )


def _apply(*extra):
    return _run("--apply", "--confirm-prefix", "p", *extra)


def _keys(table):
    return sorted(i["SK"] for i in table.scan()["Items"])


ALL_ROWS = [f"DOC#{REAL}", f"DOC#{BACK}", "METADATA"]


def test_finds_only_rows_no_upload_could_have_written():
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    found = cleanup.find_leftovers(
        [
            _row(LIVE, "METADATA"),
            _back(LIVE),
            # A real document missing one field is not a leftover.
            _row(LIVE, "DOC#DOC-000000000003", status="failed", createdAt=OLD, documentId="DOC-000000000003"),
            _row(LIVE, "DOC#icons", status="failed"),  # cleanup_stray_doc_rows.py
            _back(GONE),  # cleanup_orphaned_agent_rows.py
            _back(LIVE, "DOC-000000000004", updated="2026-01-09T12:00:00Z"),
            _row(BUSY, "METADATA"),
            _row(BUSY, f"KB#{BUSY}", migrationState="verify"),
            _back(BUSY),
        ],
        now,
        24,
    )
    assert [(f.agent_id, f.document_id, f.skip) for f in found] == [
        (BUSY, BACK, "upgrade running"),
        (LIVE, BACK, ""),
        (LIVE, "DOC-000000000004", "too recent"),
    ]


def test_report_only_changes_nothing(env, capsys):
    before = set(env.vectors.keys)
    assert _run() == 0
    assert _keys(env.table) == ALL_ROWS
    assert env.vectors.keys == before and env.managed == []
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("REPORT ONLY")
    assert json.loads(out[1])["searchablePieces"] == 150


def test_apply_requires_the_prefix_confirmation(env):
    assert _run("--apply") == 2
    assert _run("--apply", "--confirm-prefix", "other") == 2
    assert _keys(env.table) == ALL_ROWS


def test_apply_removes_the_text_then_the_row_and_nothing_else(env):
    assert _apply() == 0
    assert _keys(env.table) == [f"DOC#{REAL}", "METADATA"]
    assert env.vectors.keys == {f"{REAL}#0"}
    assert env.managed == [BACK]


def test_the_row_stays_when_the_text_could_not_be_removed(env):
    env.vectors.delete_works = False
    assert _apply() == 1
    assert _keys(env.table) == ALL_ROWS


def test_the_row_stays_when_the_managed_delete_fails(env, monkeypatch):
    monkeypatch.setattr(cleanup, "remove_from_managed", lambda item: False)
    assert _apply() == 1
    assert _keys(env.table) == ALL_ROWS


def test_a_row_with_a_file_still_stored_is_left(env, capsys):
    env.s3.put_object(Bucket=BUCKET, Key=f"assistants/{LIVE}/documents/{BACK}/a.pdf", Body=b"x")
    assert _apply() == 0
    assert _keys(env.table) == ALL_ROWS
    assert f"{BACK}#0" in env.vectors.keys
    assert "a file is still stored" in capsys.readouterr().out
