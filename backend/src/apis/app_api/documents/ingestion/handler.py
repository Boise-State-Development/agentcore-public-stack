"""
Lambda handler for document ingestion pipeline
Triggered by S3 event when document is uploaded.
Orchestrates the full processing pipeline.
"""

print("DEBUG: Starting handler.py")
import logging

print("DEBUG: Imported logging")
import json

print("DEBUG: Imported json")
import os

print("DEBUG: Imported os")
import asyncio

print("DEBUG: Imported asyncio")
from typing import Any, Dict, Optional

# Set environment variables for model caching BEFORE importing other modules
# This ensures we use the baked-in models and avoid read-only errors in Lambda
if os.environ.get("AWS_EXECUTION_ENV"):
    print("DEBUG: Setting environment variables")
    # DOCLING_ARTIFACTS_PATH is the CRITICAL variable for docling
    os.environ.setdefault("DOCLING_ARTIFACTS_PATH", "/opt/ml/models/docling-artifacts")
    # HF_HOME points to baked-in tokenizer for HybridChunker
    os.environ.setdefault("HF_HOME", "/opt/ml/models/huggingface")
    # Prevent docling/HybridChunker from trying to download models/tokenizers at runtime
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    # Explicitly disable NNPACK to prevent noisy warnings/errors in Lambda
    os.environ["USE_NNPACK"] = "0"

    # Suppress known noisy warnings from PyTorch in Lambda
    import warnings

    warnings.filterwarnings("ignore", message=".*Could not initialize NNPACK.*")
    warnings.filterwarnings("ignore", message=".*Error in cpuinfo.*")
    warnings.filterwarnings("ignore", message=".*failed to parse the list of.*")

print("DEBUG: Finished top-level code")
logger = logging.getLogger(__name__)
if len(logging.getLogger().handlers) > 0:
    logging.getLogger().setLevel(logging.INFO)
else:
    logging.basicConfig(level=logging.INFO)


def _get_mime_type_from_extension(filename: str) -> Optional[str]:
    """
    Map file extension to MIME type as fallback when S3 ContentType is missing
    """
    ext = os.path.splitext(filename)[1].lower()
    extension_to_mime = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".doc": "application/msword",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".txt": "text/plain",
        ".rtf": "text/rtf",
        ".md": "text/markdown",
        ".sql": "text/plain",
        ".csv": "text/csv",
        ".html": "text/html",
        ".htm": "text/html",
        ".xhtml": "application/xhtml+xml",
        ".xml": "application/xml",
        ".json": "application/json",
        ".asciidoc": "text/asciidoc",
        ".adoc": "text/asciidoc",
        ".asc": "text/asciidoc",
    }
    return extension_to_mime.get(ext)


def _detect_mime_type(content_type: Optional[str], filename: str) -> str:
    """
    Detect MIME type from S3 ContentType or file extension
    """
    # Browsers report .sql as application/sql, application/x-sql or nothing, none of
    # which Docling knows. SQL is plain text, so the extension wins for these files.
    if os.path.splitext(filename)[1].lower() == ".sql":
        return "text/plain"

    # First, try S3 ContentType (most reliable)
    if content_type:
        return content_type

    # Fallback to file extension
    mime_type = _get_mime_type_from_extension(filename)
    if mime_type:
        return mime_type

    # Last resort: default to text/plain
    logger.warning(f"Could not determine MIME type for {filename}, defaulting to text/plain")
    return "text/plain"


# Load .env for local testing (Lambda won't have dotenv installed)
if not os.environ.get("AWS_EXECUTION_ENV"):  # Not in Lambda
    try:
        from pathlib import Path

        from dotenv import load_dotenv

        env_path = Path(__file__).parent.parent.parent.parent.parent / ".env"
        if env_path.exists():
            load_dotenv(dotenv_path=env_path)
    except ImportError:
        pass  # dotenv not installed, running in Lambda


def _resolve_engine(assistant_id: str) -> str:
    """Which engine serves this knowledge base: ``managed`` or ``s3vectors``.

    Delegates to ``records.resolve_engine`` rather than reading the attribute
    here, so "absence means legacy" has exactly one definition in the codebase —
    the same call the managed ingestion consumer makes for the mirror-image
    decision.

    **Failures resolve to legacy, deliberately.** The two ways to be wrong are
    not symmetric:

    * Wrong towards legacy on a promoted knowledge base: the document is indexed
      twice and the two writers race on status. Wasteful and untidy, but the
      document still ends up correct, because the managed consumer is also
      running and it owns the terminal state.
    * Wrong towards skipping on a legacy knowledge base: nothing indexes the
      document at all. It sits un-ingested with no error, and the only path back
      is a re-upload.

    The second is much worse, so an unreadable record runs the legacy pipeline.
    This is the same convention as ``resolver.load_record``, which treats a
    failed read and an absent record identically on the grounds that "an absent
    opinion is the legacy opinion".
    """
    from apis.shared.kb_backend.records import ENGINE_LEGACY, get_kb_record, resolve_engine

    try:
        return resolve_engine(get_kb_record(assistant_id, assistant_id))
    except Exception as exc:  # noqa: BLE001 — see the docstring: legacy is the safe default
        logger.warning(
            f"could not resolve the retrieval engine for assistant {assistant_id}; "
            f"running the legacy pipeline, which is the safe default: {exc}"
        )
        return ENGINE_LEGACY


async def async_lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Async implementation of the Lambda handler
    """
    from status import DocumentGone, create_status_manager

    # Function-local like every other import in this module: the Lambda image
    # keeps its cold start down by not importing anything at module scope that a
    # given invocation might not need.
    from apis.shared.kb_backend.records import ENGINE_MANAGED

    # Initialize status manager
    status_manager = create_status_manager()

    try:
        logger.info(f"Received S3 event: {json.dumps(event)}")

        # 1. Parse event and extract metadata
        event_data = _parse_s3_event(event)
        if event_data is None:
            # Not a document (an agent icon, say). Success, not failure: raising
            # or returning an error would record a bogus DOC# row or redeliver
            # an object that will never be a document.
            return {"statusCode": 200, "body": json.dumps({"message": "Skipped: not an assistant document key"})}

        # 1a. Routing exclusivity (design §537, Requirement 10.5). A promoted
        # knowledge base is served by the managed backend, and the managed
        # ingestion consumer is triggered by the same S3 upload through
        # EventBridge. So for those documents this pipeline must do NOTHING:
        # not parse, not embed, and above all not write document status.
        #
        # Both halves matter, and the status half is the one that bit us:
        #
        #   * Indexing anyway spends Docling time and S3 Vectors storage on
        #     vectors that retrieval will never read, because `resolve_backend`
        #     sends a promoted record to the managed adapter with no fallback.
        #   * Writing status anyway means two writers own one field and the last
        #     one wins by luck. Measured in dev: a PDF was marked `complete` by
        #     this pipeline 65 s before the managed KB could answer for it, and
        #     an image-only PDF that Docling could not parse at all was marked
        #     `failed` while the managed KB was serving it perfectly. Reverse the
        #     finishing order and a good document reads `failed` forever.
        #
        # Deliberately keyed on the *engine*, not on "has a KB record" or on
        # `migrationState`: during `shadow` and `verify` the legacy path is still
        # authoritative and must keep working (Requirements 16.1, 16.6). Only
        # `promote` writes `retrievalEngine`, so only a promoted knowledge base
        # is skipped here.
        engine = _resolve_engine(event_data["assistant_id"])
        if engine == ENGINE_MANAGED:
            logger.info(
                f"skipping document {event_data['document_id']} for assistant "
                f"{event_data['assistant_id']}: it is served by the {engine!r} "
                f"engine, so the managed ingestion consumer owns this document "
                f"and its status"
            )
            return {
                "statusCode": 200,
                "body": json.dumps(
                    {
                        "message": "Skipped: knowledge base is served by the managed engine",
                        "assistant_id": event_data["assistant_id"],
                        "document_id": event_data["document_id"],
                        "engine": engine,
                    }
                ),
            }

        # 2. Update status to 'chunking'
        logger.info("Starting document processing")
        await status_manager.mark_chunking(assistant_id=event_data["assistant_id"], document_id=event_data["document_id"])

        # 3. Download and process document
        await _process_document_pipeline(
            bucket=event_data["bucket"],
            key=event_data["key"],
            assistant_id=event_data["assistant_id"],
            document_id=event_data["document_id"],
            filename=event_data["filename"],
            status_manager=status_manager,
            s3_key=event_data["s3_key"],
        )

        return {
            "statusCode": 200,
            "body": json.dumps(
                {
                    "message": "Document processed successfully",
                    "assistant_id": event_data["assistant_id"],
                    "document_id": event_data["document_id"],
                    "filename": event_data["filename"],
                }
            ),
        }

    except DocumentGone as gone:
        # Success: the owner deleted it, so there is nothing to finish or retry.
        logger.info(f"Stopped processing: {gone}")
        return {"statusCode": 200, "body": json.dumps({"message": "Skipped: the document was deleted"})}

    except Exception as e:
        logger.error(f"Error processing document: {e}", exc_info=True)

        # Update document status to 'failed' with error message
        try:
            # Re-parse event data safely to ensure we have IDs for status update
            event_data = _parse_s3_event(event)
            if event_data is None:
                raise ValueError("not an assistant document key")
            await status_manager.mark_failed(assistant_id=event_data["assistant_id"], document_id=event_data["document_id"], exception=e)
        except DocumentGone as gone:
            logger.info(f"Not recording the failure: {gone}")
        except Exception as status_error:
            logger.error(f"Failed to update status to 'failed': {status_error}", exc_info=True)

        return {"statusCode": 500, "body": json.dumps({"error": str(e)})}


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Synchronous entrypoint for AWS Lambda.
    Wraps the async handler using asyncio.run().
    """
    return asyncio.run(async_lambda_handler(event, context))


def _parse_s3_event(event: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """
    Parse S3 event to extract metadata.

    Returns ``None`` for an object that is not an assistant document, which the
    caller skips without writing any status.
    """
    from urllib.parse import unquote_plus

    if not event.get("Records") or len(event["Records"]) == 0:
        raise ValueError("Invalid S3 event: No Records found")

    record = event["Records"][0]
    s3_data = record.get("s3", {})

    bucket = s3_data.get("bucket", {}).get("name")
    object_data = s3_data.get("object", {})
    key = object_data.get("key")

    if not bucket or not key:
        raise ValueError(f"Invalid S3 event: Missing bucket or key. bucket={bucket}, key={key}")

    # URL-decode the S3 key to handle special characters (spaces, parentheses, etc.)
    # S3 event notifications URL-encode keys, but GetObject expects the original key
    key = unquote_plus(key)

    # Check if metadata is already in object (test event format)
    assistant_id = object_data.get("assistant_id")
    document_id = object_data.get("document_id")
    filename = object_data.get("filename")

    if assistant_id and document_id and filename:
        return {"bucket": bucket, "key": key, "s3_key": key, "assistant_id": assistant_id, "document_id": document_id, "filename": filename}

    # Real S3 event format - parse from key path. Only one layout is a document:
    #
    #     assistants/{assistant_id}/documents/{document_id}/{filename}
    #
    # The bucket also holds other objects under `assistants/` — agent icons at
    # `assistants/{assistant_id}/icons/{digest}.{ext}` — and the S3 notification
    # cannot exclude them: its filter is prefix/suffix only, and the variable
    # assistant id comes before `documents/`. Parsing loosely read an icon as
    # document_id="icons" and left a failed `DOC#icons` row on the agent, so
    # anything else is skipped rather than guessed at.
    key_parts = key.split("/")
    if len(key_parts) < 5 or key_parts[0] != "assistants" or key_parts[2] != "documents":
        logger.info(f"Skipping S3 object that is not an assistant document: {key}")
        return None

    assistant_id = key_parts[1]
    document_id = key_parts[3]
    filename = "/".join(key_parts[4:])
    if not assistant_id or not document_id or not filename:
        logger.info(f"Skipping S3 object with an incomplete document key: {key}")
        return None

    return {"bucket": bucket, "key": key, "s3_key": key, "assistant_id": assistant_id, "document_id": document_id, "filename": filename}


async def _process_document_pipeline(bucket: str, key: str, assistant_id: str, document_id: str, filename: str, status_manager, s3_key: str) -> None:
    """
    Execute the full document processing pipeline
    """
    import boto3
    from embeddings.bedrock_embeddings import (
        delete_vectors_for_document_deterministic,
        generate_embeddings,
        store_embeddings_in_s3,
        validate_and_split_chunks,
    )
    from processors import is_docling_supported, process_with_docling
    from status import DocumentGone

    # 1. Download document from S3r
    s3_client = boto3.client("s3")
    try:
        response = s3_client.get_object(Bucket=bucket, Key=key)
        file_content = response["Body"].read()
        content_type = response.get("ContentType")
    except Exception as e:
        logger.error(f"Failed to download S3 object {bucket}/{key}: {str(e)}")
        raise e

    # 1.5. Validate file size (fail fast before expensive processing)
    MAX_FILE_SIZE_MB = 20  # Adjust based on acceptable processing time
    file_size_mb = len(file_content) / (1024 * 1024)

    if file_size_mb > MAX_FILE_SIZE_MB:
        error_msg = f"File too large ({file_size_mb:.1f}MB). Maximum size is {MAX_FILE_SIZE_MB}MB. Large files may take 5+ minutes to process."
        logger.error(error_msg)
        raise ValueError(error_msg)

    logger.info(f"File size: {file_size_mb:.2f}MB")

    # 2. Detect file type
    mime_type = _detect_mime_type(content_type, filename)
    logger.info(f"MIME type detected: {mime_type}")

    if not is_docling_supported(mime_type, filename):
        raise ValueError(f"Unsupported file type: {mime_type}. Docling does not support this format.")

    # 3. Process AND Chunk via Docling with progress tracking
    # Define progress callback to update status during chunking
    async def update_chunking_progress(chunk_count: int) -> None:
        """Update chunk count in DynamoDB during chunking process"""
        logger.info(f"Updating chunking progress: {chunk_count} chunks processed")
        try:
            result = await status_manager.update_status(
                assistant_id=assistant_id,
                document_id=document_id,
                new_status="chunking",  # Stay in chunking status
                chunk_count=chunk_count,
            )
            if result:
                logger.info(f"Successfully updated chunking progress to {chunk_count} chunks")
            else:
                logger.warning(f"Status update returned False for {chunk_count} chunks")
        except DocumentGone:
            # Docling's loop swallows whatever this raises; mark_embedding stops the run.
            logger.info(f"Document {document_id} was deleted while chunking")
        except Exception as e:
            logger.error(f"Failed to update chunking progress: {e}", exc_info=True)
            # Don't raise - we don't want status update failures to break chunking

    chunks = await process_with_docling(file_content, mime_type, filename, progress_callback=update_chunking_progress)

    if not chunks:
        raise ValueError(f"Docling produced zero chunks for file: {filename}")

    logger.info(f"Docling produced {len(chunks)} layout-aware chunks. Skipping recursive splitter.")

    # Update status to 'embedding' with chunk count
    # (stops here, before paying for embeddings, when the document was deleted)
    await status_manager.mark_embedding(assistant_id=assistant_id, document_id=document_id, chunk_count=len(chunks))

    # 4. Validate token counts and split oversized chunks, then generate embeddings
    chunks = validate_and_split_chunks(chunks)
    embeddings = await generate_embeddings(chunks)
    logger.info(f"Embeddings generated for {len(embeddings)} chunks")

    # 5. Store in vector store
    await store_embeddings_in_s3(assistant_id, document_id, chunks, embeddings, {"filename": filename, "s3_key": key})

    # Get vector store identifier
    vector_store_id = os.environ.get("VECTOR_STORE_INDEX_NAME", "assistants-index")

    # Update status to 'complete'
    try:
        await status_manager.mark_complete(assistant_id=assistant_id, document_id=document_id, vector_store_id=vector_store_id)
    except DocumentGone:
        # Deleted while its text was being stored. The delete's own cleanup may
        # have run before these vectors existed, so remove them here. With no row
        # left, retrieval does not serve them even if this fails.
        try:
            await delete_vectors_for_document_deterministic(document_id, len(chunks))
        except Exception as e:
            logger.error(f"Could not remove the vectors of deleted document {document_id}: {e}", exc_info=True)
        raise
    logger.info("Embeddings stored, processing complete")

    # KB sync shrinkage cleanup: vectors are overwritten in place, so a
    # re-ingested document that produced FEWER chunks strands its old tail
    # ({doc_id}#{new..prev-1}). The kb-sync worker stashes the pre-sync
    # chunk count; pop it (atomic) and delete the tail if we shrank. Uses
    # len(chunks) post-split — the true vector count this run wrote (the
    # stored chunkCount predates validate_and_split, same as other delete
    # paths).
    previous_count = await status_manager.pop_previous_chunk_count(assistant_id=assistant_id, document_id=document_id)
    if previous_count and previous_count > len(chunks):
        from embeddings.bedrock_embeddings import delete_vector_tail
        deleted = await delete_vector_tail(document_id, len(chunks), previous_count)
        logger.info(f"Shrinkage cleanup: removed {deleted} stale tail vectors for document {document_id}")

    # Test s3vector dump (Optional debugging)
    # await test_s3vector_dump()
