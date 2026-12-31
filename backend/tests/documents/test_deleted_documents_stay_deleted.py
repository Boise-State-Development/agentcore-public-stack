"""A document deleted while it is being processed must stay deleted.

``UpdateItem`` is an upsert. A status write that landed after the delete recreated the
``DOC#`` row as ``complete`` with nothing else on it: hidden from the owner's list, but
enough for retrieval to keep serving the text they had deleted.
"""

from __future__ import annotations

import json
import sys
import types
from typing import Any, List

import pytest

from apis.app_api.documents.ingestion import handler as handler_module
from apis.app_api.documents.ingestion import status as status_module
from apis.app_api.documents.ingestion.embeddings import bedrock_embeddings as ingestion_embeddings
from apis.app_api.documents.services import document_service
from apis.app_api.kb_sync import records, worker
from apis.app_api.file_sources.models import DownloadedFile
from tests.lambdas.conftest import assistants_table, aws  # noqa: F401

AST = "ast-1"
DOC = "DOC-000000000001"
KEY = {"PK": f"AST#{AST}", "SK": f"DOC#{DOC}"}


def _put(table, **fields: Any) -> None:
    table.put_item(Item={**KEY, "documentId": DOC, "status": "embedding", **fields})


def _row(table):
    return table.get_item(Key=KEY).get("Item")


@pytest.mark.asyncio
class TestStatusWrites:
    @pytest.mark.parametrize("status", ["chunking", "embedding", "complete", "failed"])
    async def test_the_pipeline_never_recreates_a_deleted_document(self, assistants_table, status):  # noqa: F811
        manager = status_module.DocumentStatusManager(assistants_table.name)
        with pytest.raises(status_module.DocumentGone):
            await manager.update_status(AST, DOC, status)
        assert _row(assistants_table) is None

    async def test_the_pipeline_leaves_a_document_being_deleted(self, assistants_table):  # noqa: F811
        _put(assistants_table, status="deleting")
        manager = status_module.DocumentStatusManager(assistants_table.name)
        with pytest.raises(status_module.DocumentGone):
            await manager.mark_complete(AST, DOC, "index")
        assert _row(assistants_table)["status"] == "deleting"

    async def test_the_pipeline_still_updates_a_live_document(self, assistants_table):  # noqa: F811
        _put(assistants_table)
        manager = status_module.DocumentStatusManager(assistants_table.name)
        assert await manager.mark_complete(AST, DOC, "index") is True
        assert _row(assistants_table)["status"] == "complete"

    async def test_popping_the_previous_count_never_recreates_it(self, assistants_table):  # noqa: F811
        manager = status_module.DocumentStatusManager(assistants_table.name)
        assert await manager.pop_previous_chunk_count(AST, DOC) is None
        assert _row(assistants_table) is None

    async def test_the_app_never_recreates_it(self, assistants_table):  # noqa: F811
        assert await document_service.update_document_status(AST, DOC, "failed", error_message="x") is None
        assert _row(assistants_table) is None
        _put(assistants_table, status="deleting")
        assert await document_service.update_document_status(AST, DOC, "failed", error_message="x") is None
        assert _row(assistants_table)["status"] == "deleting"


class TestSyncWrites:
    def test_no_sync_write_recreates_it(self, assistants_table):  # noqa: F811
        records.set_document_removed_from_source(AST, DOC, True, at="now")
        records.set_document_removed_from_source(AST, DOC, False)
        records.set_document_miss_count(AST, DOC, 1)
        records.clear_document_sync_policy_id(AST, DOC)
        assert records.update_document_sync_fields(AST, DOC, content_hash="h") is False
        assert _row(assistants_table) is None

    def test_a_changed_source_is_not_stored_for_it(self, assistants_table, monkeypatch):  # noqa: F811
        staged: List[Any] = []
        monkeypatch.setattr(worker, "_stage_to_s3", lambda *a: staged.append(a))
        changed = DownloadedFile(content=b"new", filename="a.pdf", content_type="application/pdf")
        document = {"s3Key": "k", "chunkCount": 1}
        assert worker._stage_changed_document(AST, DOC, document, "e", changed, "h") is False
        assert staged == [] and _row(assistants_table) is None

        _put(assistants_table)
        assert worker._stage_changed_document(AST, DOC, document, "e", changed, "h") is True
        assert len(staged) == 1


@pytest.fixture
def pipeline(assistants_table, monkeypatch):  # noqa: F811
    """The real handler and status writes, with Docling, Bedrock and S3 Vectors faked.

    ``delete_at`` names the step during which the owner deletes the document.
    """
    state = types.SimpleNamespace(delete_at="", vectors=set(), embedded=0)

    def step(name: str) -> None:
        if state.delete_at == name:
            assistants_table.delete_item(Key=KEY)

    async def chunk(_bytes, _mime, _name, progress_callback=None):
        step("chunking")
        await progress_callback(2)
        return ["a", "b"]

    async def embed(chunks):
        state.embedded += 1
        return [[0.0] for _ in chunks]

    async def store(_assistant, document_id, chunks, *_):
        step("storing")
        state.vectors |= {f"{document_id}#{i}" for i in range(len(chunks))}

    async def delete(document_id, count):
        state.vectors -= {f"{document_id}#{i}" for i in range(count)}
        return count

    # The image flattens documents/ingestion/ onto the task root.
    embeddings = types.ModuleType("embeddings")
    embeddings.bedrock_embeddings = types.SimpleNamespace(  # type: ignore[attr-defined]
        generate_embeddings=embed,
        store_embeddings_in_s3=store,
        validate_and_split_chunks=lambda c: c,
        delete_vectors_for_document_deterministic=delete,
    )
    processors = types.SimpleNamespace(is_docling_supported=lambda *_: True, process_with_docling=chunk)
    monkeypatch.setitem(sys.modules, "embeddings", embeddings)
    monkeypatch.setitem(sys.modules, "embeddings.bedrock_embeddings", embeddings.bedrock_embeddings)
    monkeypatch.setitem(sys.modules, "processors", processors)
    monkeypatch.setitem(sys.modules, "status", status_module)
    monkeypatch.setattr(handler_module, "_resolve_engine", lambda _aid: "s3vectors")

    import boto3

    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="docs-in-test")
    boto3.client("s3", region_name="us-east-1").put_object(
        Bucket="docs-in-test", Key=f"assistants/{AST}/documents/{DOC}/a.txt", Body=b"x"
    )
    return state


async def _ingest():
    s3 = {"bucket": {"name": "docs-in-test"}, "object": {"key": f"assistants/{AST}/documents/{DOC}/a.txt"}}
    return await handler_module.async_lambda_handler({"Records": [{"s3": s3}]}, None)


@pytest.mark.asyncio
class TestDeletedDuringIngestion:
    async def test_before_it_starts(self, pipeline, assistants_table):  # noqa: F811
        response = await _ingest()
        assert response["statusCode"] == 200 and "deleted" in json.loads(response["body"])["message"]
        assert _row(assistants_table) is None and pipeline.embedded == 0

    async def test_while_chunking_stops_before_paying_for_embeddings(self, pipeline, assistants_table):  # noqa: F811
        _put(assistants_table, status="uploading")
        pipeline.delete_at = "chunking"
        assert (await _ingest())["statusCode"] == 200
        assert _row(assistants_table) is None
        assert pipeline.embedded == 0 and pipeline.vectors == set()

    async def test_while_its_text_is_stored_removes_the_text(self, pipeline, assistants_table):  # noqa: F811
        _put(assistants_table, status="uploading")
        pipeline.delete_at = "storing"
        assert (await _ingest())["statusCode"] == 200
        assert _row(assistants_table) is None
        assert pipeline.vectors == set()

    async def test_a_document_nobody_deleted_completes(self, pipeline, assistants_table):  # noqa: F811
        _put(assistants_table, status="uploading")
        assert (await _ingest())["statusCode"] == 200
        assert _row(assistants_table)["status"] == "complete"
        assert pipeline.vectors == {f"{DOC}#0", f"{DOC}#1"}


def test_the_handler_can_import_every_helper_it_names():
    """The shrink cleanup imported a name this module did not export, so it failed
    after ``complete`` and marked a good document ``failed``."""
    for name in ("delete_vector_tail", "delete_vectors_for_document_deterministic"):
        assert callable(getattr(ingestion_embeddings, name))
